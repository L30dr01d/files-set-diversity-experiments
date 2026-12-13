"""One isolated Verilator run per design, retaining disabled-build LLVM profiles."""

import os
import re
import selectors
import signal
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from time import monotonic, monotonic_ns

from cwm import parse_messages

from .analyzer_coverage import profile_env, verilator_command
from .instrumented_analyzers import (
    ANALYZER_CLEANUP_SECONDS, DESIGN_TIMEOUT_SECONDS, _clear_profraws,
)
from .issues_after_filter_fast import _rules, normalize_diagnostics
from .mutation_log import MutationLog

_WRAPPER_CRASH = re.compile(r"^%Error: Verilator (?:internal fault|aborted|threw signal \d+)", re.M)
_WRAPPER_FAILURE = re.compile(
    # Verilator also uses "verilator:" for ordinary argument and input errors.
    r"^%Error: verilator: (?:Misinstalled,|re-entered |VERILATOR_ROOT is set to inconsistent path)|"
    r"^%Error: VERILATOR_ROOT=|error while loading shared libraries|"
    r"^LLVM Profile Error:|^Can't exec |^%Error: Verilator threw signal (?:1|2|9|15)\b", re.M,
)
_CRASH_SIGNALS = {
    signal.SIGABRT, signal.SIGBUS, signal.SIGFPE, signal.SIGILL, signal.SIGSEGV, signal.SIGTRAP,
}


def _diagnostics(text: str) -> tuple[list[str], bool]:
    rules = _rules("verilator")
    # CWM falls back to the first three lines when no diagnostic matches.
    # Restrict that fallback to actual error headers, including locationless errors.
    ids = []
    unknown = False
    for line in text.splitlines():
        if not re.match(r"^%Error(?:-[\w-]+)?:", line):
            continue
        if _WRAPPER_CRASH.match(line) or line.startswith((
            "%Error: Exiting due to ", "%Error: Command Failed ",
        )):
            continue
        result = parse_messages(line, **rules)
        ids.extend(match.needle_id for match in result.matches)
        unknown |= bool(result.unmatched_messages)
    return ids, unknown


MUTANT_TIMEOUT_SECONDS = 10
MUTANT_ADDRESS_BYTES = 4 * 1024**3
DIAGNOSTIC_BYTES = 8 * 1024**2


def _run_design(command, env, scratch, stream, active):
    # Limit the wrapper and its children without restricting LLVM profile files.
    if active and sys.platform == "linux":
        command = ["prlimit", f"--as={MUTANT_ADDRESS_BYTES}", "--core=0", "--", *command]
    deadline = monotonic() + (MUTANT_TIMEOUT_SECONDS if active else DESIGN_TIMEOUT_SECONDS)
    with subprocess.Popen(command, cwd=scratch, env=env, stdout=subprocess.PIPE if active else stream,
                          stderr=subprocess.STDOUT, start_new_session=True) as process:
        limit = None
        try:
            if active:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    remaining = DIAGNOSTIC_BYTES
                    while True:
                        wait = deadline - monotonic()
                        if wait <= 0 or not selector.select(wait):
                            raise subprocess.TimeoutExpired(command, MUTANT_TIMEOUT_SECONDS)
                        chunk = os.read(process.stdout.fileno(), min(65536, remaining + 1))
                        if not chunk:
                            break
                        stream.write(chunk[:remaining])
                        remaining -= len(chunk)
                        if remaining < 0:
                            limit = "output_limit"
                            break
            if limit is None:
                process.wait(timeout=max(0, deadline - monotonic()))
        except subprocess.TimeoutExpired:
            limit = "timeout"
        finally:
            if limit or process.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=ANALYZER_CLEANUP_SECONDS)
        return process.returncode, limit


def observe(path: Path, executable: Path, scratch: Path, mutant: str | None,
            log: MutationLog) -> dict:
    start = monotonic_ns()
    path = path.absolute()
    path.stat()
    scratch = scratch.resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    _clear_profraws(scratch)
    command = verilator_command(executable.absolute(), path, scratch / "mdir")
    env = {k: v for k, v in os.environ.items()
           if k not in ("VERILATOR_ROOT", "VERILATOR_BIN") and not k.startswith("cxx_")}
    env.update(profile_env(scratch))
    if mutant is not None:
        env[mutant] = "1"

    diagnostics = scratch / "diagnostics.txt"
    with diagnostics.open("wb") as stream:
        code, limit = _run_design(command, env, scratch, stream, mutant is not None)
    if limit == "output_limit":
        # Partial diagnostics cannot be compared to complete baseline messages.
        result = dict(returncode=code, ids=[], unknown=False, crash=False, timeout=False, output_limit=True)
        log.event("observation", file=path.name, mutant=mutant,
                  elapsed_ms=(monotonic_ns() - start) // 1_000_000, reason=limit, **result)
        return result
    timed_out = limit == "timeout"
    text = normalize_diagnostics(path, diagnostics.read_text(errors="replace"))
    setup_failed = bool(_WRAPPER_FAILURE.search(text))
    crash = not timed_out and not setup_failed and (
        bool(_WRAPPER_CRASH.search(text)) or -code in _CRASH_SIGNALS or code - 128 in _CRASH_SIGNALS
    )
    ids, unknown = _diagnostics(text)
    result = dict(returncode=code, ids=ids, unknown=unknown, crash=crash, timeout=timed_out)
    log.event("observation", file=path.name, mutant=mutant,
              elapsed_ms=(monotonic_ns() - start) // 1_000_000,
              **({"reason": limit} if limit else {}), **result)
    if setup_failed or (not timed_out and code in (-signal.SIGTERM, -signal.SIGKILL, -signal.SIGHUP)):
        raise RuntimeError(f"Verilator execution failed for {path.name} (status {code})")
    if mutant is None:
        if timed_out:
            raise RuntimeError(f"baseline timeout for {path.name}")
        if not any(raw.stat().st_size for raw in scratch.glob("*.profraw")):
            raise RuntimeError(f"missing baseline LLVM profile for {path.name}")
    return result


def reasons(base: dict, current: dict) -> list[str]:
    """Compare the ordered CWM matches and the Verilator wrapper exit code."""
    differences = ["ids"] if base["ids"] != current["ids"] else []
    if base["returncode"] != current["returncode"]:
        if current.get("timeout"):
            differences.append("timeout")
        elif current.get("output_limit"):
            differences.append("output_limit")
        else:
            differences.append("returncode")
    return differences
