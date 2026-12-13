import json
import signal
import sys
import time

import psutil
import pytest

from experiment_runner import mutation_observations as observations
from experiment_runner.issues_after_filter_fast import _rules
from experiment_runner.mutation_log import MutationLog
from experiment_runner.mutation_observations import observe, reasons

KNOWN = "%Error: {path}:2:3: Assigning to input/const variable: foo"
ISSUE = "assigning_to_input_const_variable"
CLEAN = dict(returncode=1, ids=[], unknown=False, crash=False, timeout=False)
MUTANT = "cxx_add_to_sub:/src/test.cpp:2:1"


@pytest.fixture
def run(tmp_path):
    path = tmp_path / "foo,bar.sv"
    path.touch()
    executable = tmp_path / "prefix/bin/verilator"
    executable.parent.mkdir(parents=True)
    log = MutationLog(tmp_path / "log.jsonl", "34", "test", 0)

    def invoke(text="", code=1, *, mutant=MUTANT, body=""):
        executable.write_text(
            f"#!{sys.executable}\nimport os, sys, pathlib\n"
            f"{body}\n"
            "pathlib.Path(os.environ['LLVM_PROFILE_FILE'].replace('%m','123')).write_bytes(b'raw')\n"
            f"print({text!r}.replace('{{path}}', sys.argv[-1]), file=sys.stderr)\n"
            f"sys.exit({code})\n"
        )
        executable.chmod(0o755)
        return observe(path, executable, tmp_path / "scratch", mutant, log)

    return invoke


def test_issue_multiplicity(run):
    base = run(f"{KNOWN}\n{KNOWN}\n%Error: Exiting due to 2 error(s)", mutant=None)
    assert base == {**CLEAN, "ids": [ISSUE, ISSUE]}
    assert reasons(base, run(KNOWN)) == ["ids"]
    assert reasons({**base, "ids": ["x", ISSUE]}, {**base, "ids": [ISSUE, "x"]}) == ["ids"]


@pytest.mark.parametrize("text", ["", "%Warning-UNUSED: xx", "- Verilator: Walltime", "%Error: ignored"])
def test_routine_and_ignored(run, text, monkeypatch):
    monkeypatch.setitem(_rules("verilator"), "ignored_regexes", ["ignored"])
    if text.endswith("ignored"):
        text = "%Error: {path}:2:3: ignored"
    assert run(text) == CLEAN


@pytest.mark.parametrize("text", ["%Error: {path}:2:3: new", "%Error: new", "%Error-NEW: new"])
def test_unknown_alongside_known(run, text):
    assert run(f"{KNOWN}\n{text}") == {**CLEAN, "ids": [ISSUE], "unknown": True}


@pytest.mark.parametrize("text,code", [
    ("%Error: Verilator internal fault, sorry.", 1),
    ("%Error: Verilator aborted.", 134),
    ("%Error: Verilator threw signal 11.", 1),
    ("", 139),
])
def test_wrapper_crash(run, text, code):
    base = run(text, code, mutant=None)
    assert base == {**CLEAN, "crash": True, "returncode": code}
    assert reasons(base, run(text, code)) == []
    assert reasons(base, run("", code)) == []


def test_timeout_kills_descendants(run, tmp_path, monkeypatch):
    assert observations.DESIGN_TIMEOUT_SECONDS == 120
    assert observations.MUTANT_TIMEOUT_SECONDS == 10
    monkeypatch.setattr(observations, "MUTANT_TIMEOUT_SECONDS", 0.5)
    result = run(body="""import subprocess
child = subprocess.Popen(['sleep', '30'])
pathlib.Path('child').write_text(str(child.pid))
child.wait()""")
    assert result == {**CLEAN, "timeout": True, "returncode": -signal.SIGKILL}
    assert reasons(CLEAN, result) == ["timeout"]
    pid = int((tmp_path / "scratch/child").read_text())
    for _ in range(100):
        if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
            return
        time.sleep(0.01)
    pytest.fail("descendant still running")


def test_no_input_is_an_observation_even_when_both_runs_fail(run):
    message = "%Error: verilator: No input Verilog file specified on command line"
    base = run(KNOWN, mutant=None)
    current = run(message)
    assert base["returncode"] == current["returncode"] == 1
    assert reasons(base, current) == ["ids"]
    assert reasons(run(message, mutant=None), current) == []


def test_setup_failure(run, tmp_path):
    with pytest.raises(FileNotFoundError):
        observe(tmp_path / "foo,bar.sv", tmp_path / "missing", tmp_path / "scratch",
                MUTANT, MutationLog(tmp_path / "log", "34", "job", 0))
    with pytest.raises(RuntimeError):
        run("%Error: verilator: Misinstalled, or VERILATOR_ROOT might need to be in environment")
    with pytest.raises(RuntimeError):
        run(body=f"os.kill(os.getpid(), {int(signal.SIGTERM)})")


def test_disabled_and_activated_environment(run, tmp_path, monkeypatch):
    monkeypatch.setenv("VERILATOR_ROOT", "/foreign")
    monkeypatch.setenv("VERILATOR_BIN", "/foreign")
    monkeypatch.setenv("cxx_other:/foo:1:1", "1")
    body = """assert 'VERILATOR_ROOT' not in os.environ and 'VERILATOR_BIN' not in os.environ
assert 'cxx_other:/foo:1:1' not in os.environ
assert '--timing' in sys.argv and '--cc' in sys.argv"""
    assert run(mutant=None, body=body + f"\nassert {MUTANT!r} not in os.environ") == CLEAN
    assert (tmp_path / "scratch/123.profraw").read_bytes() == b"raw"
    assert run(body=body + f"\nassert os.environ[{MUTANT!r}] == '1'\nprint('activated')") == CLEAN
    assert "activated" in (tmp_path / "scratch/diagnostics.txt").read_text()
    events = [json.loads(line) for line in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert any(e.get("returncode") == 1 and e["ids"] == [] and e["elapsed_ms"] >= 0 for e in events)
    with pytest.raises(RuntimeError, match="profile"):
        run(mutant=None, body="sys.exit(0)")


@pytest.mark.parametrize("sig", [9, 15])
def test_wrapper_external_interruption_is_infrastructure_failure(run, sig):
    with pytest.raises(RuntimeError, match="execution failed"):
        run(f"%Error: Verilator threw signal {sig}.", 128 + sig)


def test_only_ordered_matches_and_returncode_detect_mutants(run):
    base = run(KNOWN, mutant=None)
    assert reasons(base, run(KNOWN + "\n%Error: unknown")) == []
    assert reasons(base, run(KNOWN, code=0)) == ["returncode"]
    assert reasons(base, run(KNOWN, code=42)) == ["returncode"]
    assert reasons(base, run("", code=0)) == ["ids", "returncode"]
    assert reasons(base, run(KNOWN + "\n" + KNOWN)) == ["ids"]


@pytest.mark.parametrize("body", [
    "os.kill(os.getpid(), signal.SIGTRAP)",
    "sys.exit(133)",
])
def test_trap_is_a_crash(run, body):
    row = run(body="import signal\n" + body)
    assert row["crash"]
    assert reasons(CLEAN, row) == ["returncode"]


def test_mutant_output_limit(run, tmp_path, monkeypatch):
    monkeypatch.setattr(observations, "DIAGNOSTIC_BYTES", 128)
    result = run(body="while True: os.write(2, b'x' * 4096)")
    assert reasons(CLEAN, result) == ["output_limit"]
    assert (tmp_path / "scratch/diagnostics.txt").stat().st_size == 128
    assert run("x" * 200, mutant=None) == CLEAN


@pytest.mark.skipif(sys.platform != "linux", reason="Linux Mull runner")
def test_mutant_address_limit(run):
    assert run(body=f"""import resource
assert resource.getrlimit(resource.RLIMIT_AS)[0] == {observations.MUTANT_ADDRESS_BYTES}
""", code=0) == dict(CLEAN, returncode=0)
