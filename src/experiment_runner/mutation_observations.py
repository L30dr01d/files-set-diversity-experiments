"""One isolated Verilator run per design, retaining disabled-build LLVM profiles."""

import os
import re
import signal
import subprocess
from collections import Counter
from contextlib import suppress
from pathlib import Path
from time import monotonic_ns

from cwm import parse_messages

from .analyzer_coverage import profile_env, verilator_command
from .instrumented_analyzers import (
    ANALYZER_CLEANUP_SECONDS, DESIGN_TIMEOUT_SECONDS, _clear_profraws,
)
from .issues_after_filter_fast import _rules, normalize_diagnostics
from .mutation_log import MutationLog

_WRAPPER_CRASH = re.compile(r"^%Error: Verilator (?:internal fault|aborted|threw signal \d+)", re.M)
_WRAPPER_FAILURE = re.compile(
    r"^%Error: (?:verilator: |VERILATOR_ROOT=)|error while loading shared libraries|"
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
    timed_out = False
    with diagnostics.open("wb") as stream:
        process = subprocess.Popen(command, cwd=scratch, env=env, stdout=stream,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        try:
            process.wait(timeout=DESIGN_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            timed_out = True
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=ANALYZER_CLEANUP_SECONDS)

    code = process.returncode
    text = normalize_diagnostics(path, diagnostics.read_text(errors="replace"))
    setup_failed = bool(_WRAPPER_FAILURE.search(text))
    crash = not timed_out and not setup_failed and (
        bool(_WRAPPER_CRASH.search(text)) or -code in _CRASH_SIGNALS or code - 128 in _CRASH_SIGNALS
    )
    ids, unknown = _diagnostics(text)
    result = dict(ids=ids, unknown=unknown, crash=crash, timeout=timed_out)
    log.event("observation", file=path.name, mutant=mutant, returncode=code,
              elapsed_ms=(monotonic_ns() - start) // 1_000_000, **result)
    if setup_failed or (not timed_out and not crash and code not in (0, 1)):
        raise RuntimeError(f"Verilator execution failed for {path.name} (status {code})")
    if mutant is None:
        if crash or timed_out:
            raise RuntimeError(f"baseline {'crash' if crash else 'timeout'} for {path.name}")
        if not any(raw.stat().st_size for raw in scratch.glob("*.profraw")):
            raise RuntimeError(f"missing baseline LLVM profile for {path.name}")
    return result


def reasons(base: dict, current: dict) -> list[str]:
    differences = ["ids"] if Counter(base["ids"]) != Counter(current["ids"]) else []
    return differences + [flag for flag in ("unknown", "crash", "timeout") if current[flag]]
