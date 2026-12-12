import json
from datetime import UTC, datetime

import pytest

from experiment_runner.mutation_log import MutationLog


def test_failure_is_flushed(tmp_path, capsys):
    path = tmp_path / "logs" / "execute-2.jsonl"
    log = MutationLog(path, "34_mutations", "execute-2", 0)
    error = RuntimeError("profile missing\nraw compiler output")
    with pytest.raises(RuntimeError) as caught:
        with log.stage("execute", mutant=2):
            log.event("design", file="a.sv", source="module secret;", stderr="raw compiler output")
            assert len(path.read_text().splitlines()) == 2
            raise error

    assert caught.value is error
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [r["event"] for r in rows] == ["start", "design", "failed"]
    for row in rows:
        assert datetime.fromisoformat(row["time"]).tzinfo == UTC
        assert row["experiment"] == "34_mutations"
        assert row["stage"] == "execute"
        assert row["job"] == "execute-2"
        assert row["seed"] == 0
        assert row["mutant"] == 2
    assert rows[1]["file"] == "a.sv"
    assert rows[2]["reason"] == "profile missing"
    assert rows[2]["elapsed_ms"] >= 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "failed" in captured.err and "profile missing" in captured.err
    assert "secret" not in path.read_text() + captured.err
    assert "raw compiler output" not in path.read_text() + captured.err


def test_success_appends_on_retry(tmp_path):
    path = tmp_path / "logs" / "baseline.jsonl"
    for attempt in (1, 2):
        with MutationLog(path, "34_mutations", "baseline", 0).stage("baseline", attempt=attempt):
            pass
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(r["event"], r["attempt"]) for r in rows] == [
        ("start", 1), ("finished", 1), ("start", 2), ("finished", 2)
    ]
    assert rows[-1]["elapsed_ms"] >= 0


def test_log_write_error_preserves_stage_failure(tmp_path):
    path = tmp_path / "baseline.jsonl"
    log = MutationLog(path, "34_mutations", "baseline", 0)
    with pytest.raises(RuntimeError, match="profile missing"):
        with log.stage("baseline"):
            path.unlink()
            path.mkdir()
            raise RuntimeError("profile missing")


def test_closed_stderr_preserves_stage_failure(tmp_path, monkeypatch):
    log = MutationLog(tmp_path / "log.jsonl", "34_mutations", "baseline", 0)
    with (tmp_path / "stderr").open("w") as stream:
        monkeypatch.setattr("sys.stderr", stream)
        with pytest.raises(RuntimeError, match="profile missing"):
            with log.stage("baseline"):
                stream.close()
                raise RuntimeError("profile missing")
    assert json.loads(log.path.read_text().splitlines()[-1])["event"] == "failed"
