import json
from dataclasses import replace

import pytest

from experiment_runner.cli import main
from experiment_runner.config import ConfigError, load_config, parse_config


def test_t5_matrix(tmp_path, monkeypatch, capsys):
    experiment = {
        "id": "35_t5_classification",
        "type": "t5_classification",
        "title": "t5 file classification · 1-NN",
        "datasets": ["t5"],
        "tools": [],
        "disable_reason": "Awaiting full seed-0 verification",
    }
    config = tmp_path / "experiments.json"

    def save(raw):
        config.write_text(json.dumps({"experiments": [raw]}))

    save(experiment)
    disabled, = load_config(tmp_path)
    enabled = replace(disabled, disable_reason=None)
    for invalid in ({"datasets": ["other"]}, {"tools": ["fast"]}):
        with pytest.raises(ConfigError):
            parse_config({"experiments": [experiment | invalid]})

    from experiment_runner.t5 import commands

    assert commands.jobs(disabled, False) == []
    assert len(commands.jobs(disabled, True)) == 4
    assert len({(j["method"], j["seed"]) for j in commands.jobs(enabled, False)}) == 40
    assert all(j["seed"] == 0 for j in commands.jobs(enabled, True))
    assert main(["t5-matrix", disabled.id, "--pilot"], root=tmp_path) == 0
    assert json.loads(capsys.readouterr().out) == {"include": commands.jobs(disabled, True)}
    combined = ["t5-matrix", disabled.id, "--with-pilot"]
    assert main(combined, root=tmp_path) == 0
    pilots = json.loads(capsys.readouterr().out)["include"]
    assert pilots == [dict(row, mode="pilot") for row in commands.jobs(disabled, True)]

    work = tmp_path / "work"
    results = tmp_path / "results"
    prepared = []
    monkeypatch.setattr(commands, "prepare", lambda source, path: prepared.append((source, path)))
    assert main(["t5-prepare", disabled.id, "--source", "archive.zip", "--work", str(work)],
                root=tmp_path) == 0
    assert prepared == [(str(tmp_path / "archive.zip"), work)]

    work.mkdir()
    calls = []

    def run(method, seed, path, workers, scratch):
        assert scratch.parent == work and scratch.is_dir()
        calls.append((method, seed, path, workers))
        return {"correct": 5}

    def call_timed(fn, args, *, raise_errors):
        assert fn is run
        assert raise_errors
        return fn(*args)

    monkeypatch.setattr(commands.trial, "run_trial", run)
    monkeypatch.setattr(commands.trial, "available_workers", lambda: 3)
    monkeypatch.setattr(commands.timeout, "call_timed", call_timed)
    trial = ["t5-trial", disabled.id, "--method", "lzjd", "--work", str(work),
             "--results-dir", str(results), "--seed"]
    assert main(trial + ["0"], root=tmp_path) == 1
    assert main(trial + ["1", "--pilot"], root=tmp_path) == 1
    assert calls == []
    assert main(trial + ["0", "--pilot"], root=tmp_path) == 0
    assert calls == [("lzjd", 0, work, 3)]
    measurement = f"{disabled.id}.lzjd.seed-0"
    target = results / disabled.id / f"{measurement}.0.json"
    assert json.loads(target.read_text()) == {
        "experiment": disabled.id,
        "measurement": measurement,
        "dataset": "t5",
        "column": "lzjd",
        "payload": {"correct": 5},
    }
    monkeypatch.setattr(commands.timeout, "call_timed", lambda *args, **kwargs: None)
    assert main(trial + ["0", "--pilot"], root=tmp_path) == 1
    assert not target.exists()

    del experiment["disable_reason"]
    save(experiment)
    assert main(combined, root=tmp_path) == 0
    rows = json.loads(capsys.readouterr().out)["include"]
    assert len(rows) == 44
    assert rows == pilots + [dict(row, mode="full") for row in commands.jobs(enabled, False)]
    monkeypatch.setattr(commands.timeout, "call_timed", call_timed)
    assert main(trial + ["10"], root=tmp_path) == 1
    assert calls == [("lzjd", 0, work, 3)]
    capsys.readouterr()
    assert main(["matrix", "--ids", json.dumps([enabled.id])], root=tmp_path) == 0
    assert json.loads(capsys.readouterr().out) == {"include": []}
    ordinary_calls = []
    monkeypatch.setattr("experiment_runner.cli.run_worker", lambda *args: ordinary_calls.append(args))
    assert main(["worker", enabled.id, "--results-dir", str(results)], root=tmp_path) == 1
    assert main(["run", enabled.id], root=tmp_path) == 1
    assert ordinary_calls == []


def test_t5_timeout_removes_scratch_and_preserves_inputs(tmp_path, monkeypatch):
    from experiment_runner.t5 import commands

    work = tmp_path / "work"
    manifests = work / "manifests"
    manifests.mkdir(parents=True)
    (work / "t5.zip").write_bytes(b"archive")
    (manifests / "0.json").write_text("manifest")

    def timed_out(fn, args, **kwargs):
        # A killed worker cannot clean up its own extraction and feature files.
        scratch = args[4]
        (scratch / "corpus").mkdir()
        (scratch / "corpus" / "sample.txt").touch()
        (scratch / "sketches").touch()
        return None

    monkeypatch.setattr(commands.timeout, "call_timed", timed_out)
    assert main(["t5-trial", "35_t5_classification", "--pilot", "--method", "lzjd",
                 "--work", str(work), "--results-dir", str(tmp_path / "results"),
                 "--seed", "0"]) == 1
    assert set(work.iterdir()) == {work / "t5.zip", manifests}
    assert (work / "t5.zip").read_bytes() == b"archive"
    assert (manifests / "0.json").read_text() == "manifest"
