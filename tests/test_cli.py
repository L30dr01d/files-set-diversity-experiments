import json
import pytest
from pathlib import Path

from experiment_runner.cli import main, matrix_payload
from experiment_runner.config import Experiment


def test_matrix_payload_is_include_of_ids():
    experiments = [
        Experiment("a", "score_per_measure", "t", ("d",), ("m",)),
        Experiment("b", "score_per_measure", "t", ("d",), ("m",), parallelize=False),
    ]
    a, b = matrix_payload(experiments)["include"]
    assert (a["experiment_id"], b["experiment_id"]) == ("a", "b")
    assert a["id"] != b["id"]
    assert a["slots"] == b["slots"] == ["score_per_measure.data=d.tools=m"]


def _layout(root: Path) -> None:
    (root / "datasets" / "ds_one").mkdir(parents=True)
    (root / "tools" / "fake-measure").mkdir(parents=True)
    (root / "datasets" / "ds_one" / "a.txt").write_text("a")
    (root / "experiments.json").write_text(
        json.dumps(
            {
                "experiments": [
                    {
                        "id": "ex1",
                        "type": "score_per_measure",
                        "title": "Viewer title",
                        "datasets": ["ds_one"],
                        "tools": ["fake-measure"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )


def test_matrix_cli_prints_include(tmp_path: Path, capsys):
    _layout(tmp_path)
    assert main(["matrix"], root=tmp_path) == 0
    payload = json.loads(capsys.readouterr().out)
    row, = payload["include"]
    assert row["experiment_id"] == "ex1"
    assert row["slots"] == ["score_per_measure.data=ds_one.tools=fake-measure"]


def test_run_unknown_id_exits_one(tmp_path: Path, capsys):
    _layout(tmp_path)
    assert main(["run", "nope"], root=tmp_path) == 1
    assert "nope" in capsys.readouterr().err


def test_missing_json_exits_one(tmp_path: Path, capsys):
    assert main(["matrix"], root=tmp_path) == 1
    assert "experiments.json" in capsys.readouterr().err


@pytest.mark.parametrize(("kind", "columns"), [
    ("score_per_measure", ["fake-measure"]),
    ("measure_per_set", ["fake-measure"]),
    ("score_for_fastr", ["FAST++", "FAST-CS"]),
    ("score_for_random_filter", ["fake-measure"]),
    ("coverage_with_filter_fast", ["coverage"]),
    ("coverage_with_filter_panhard", ["coverage"]),
])
def test_whole_experiment_workers_write_common_records(tmp_path, monkeypatch, kind, columns):
    _layout(tmp_path)
    config = tmp_path / "experiments.json"
    payload = json.loads(config.read_text())
    payload["experiments"][0]["type"] = kind
    if kind.endswith("_panhard"):
        payload["experiments"][0]["options"] = {"ranking": "dpi"}
    config.write_text(json.dumps(payload))
    monkeypatch.setattr("experiment_runner.worker.compute_measurement", lambda exp, ds, cols, *args: dict.fromkeys(cols))
    results = tmp_path / "results"
    job_id = "ex1" if kind.startswith("coverage_") else "ex1.1"
    assert main(["worker", job_id, "--results-dir", str(results)], root=tmp_path) == 0
    records = [json.loads(file.read_text()) for file in sorted(results.rglob("*.json"))]
    assert records == [dict(experiment="ex1", measurement=job_id, dataset="ds_one", column=col, payload=None)
                       for col in columns]
    assert [p.name for p in results.rglob("*") if p.is_file() and p.suffix != ".json"] == [f"{job_id}.html"]
    assert main(["aggregate", "--results-dir", str(results), "--output-dir", str(tmp_path/"plots")], root=tmp_path) == 0
    assert (tmp_path/"plots/ex1.html").is_file()


def test_disabled_experiment_is_excluded_from_matrix_but_runs_manually(tmp_path, monkeypatch, capsys):
    _layout(tmp_path)
    config = tmp_path / "experiments.json"
    payload = json.loads(config.read_text())
    payload["experiments"][0]["disable_reason"] = "Temporarily too slow"
    config.write_text(json.dumps(payload))
    assert main(["matrix"], root=tmp_path) == 0
    assert json.loads(capsys.readouterr().out) == {"include": []}
    called = []
    monkeypatch.setattr("experiment_runner.worker.compute_measurement", lambda exp, ds, cols, *args: called.append(exp.id) or dict.fromkeys(cols))
    assert main(["run", "ex1"], root=tmp_path) == 0
    assert called == ["ex1"]
    assert (tmp_path/"output/ex1.html").is_file()


def test_matrix_rejects_invalid_disable_reasons(tmp_path, capsys):
    _layout(tmp_path)
    config = tmp_path / "experiments.json"
    payload = json.loads(config.read_text())
    for reason in [None, "", "  ", False, 42]:
        payload["experiments"][0]["disable_reason"] = reason
        config.write_text(json.dumps(payload))
        assert main(["matrix"], root=tmp_path) == 1
        assert "disable_reason" in capsys.readouterr().err


@pytest.mark.parametrize("fields, expected", [({}, False), ({"parallelize": False}, False), ({"parallelize": True}, True)])
def test_parallelize_config(tmp_path, fields, expected):
    from experiment_runner.config import ConfigError, parse_config

    _layout(tmp_path)
    payload = json.loads((tmp_path / "experiments.json").read_text())
    raw = payload["experiments"][0]
    raw.update(fields)
    exp, = parse_config(payload)
    assert exp.parallelize is expected
    for invalid in (None, 1, "true"):
        raw["parallelize"] = invalid
        with pytest.raises(ConfigError, match="parallelize"):
            parse_config(payload)


@pytest.mark.parametrize("failure", ["exception", "timeout"])
def test_batch_worker_by_identity(tmp_path, monkeypatch, failure):
    from experiment_runner.config import load_config
    from experiment_runner.results import collect_cells

    _layout(tmp_path)
    (tmp_path / "datasets/ds_two").mkdir()
    path = tmp_path / "experiments.json"
    doc = json.loads(path.read_text())
    doc["experiments"][0]["datasets"].append("ds_two")
    path.write_text(json.dumps(doc))
    exp, = load_config(tmp_path)
    row, = matrix_payload([exp])["include"]
    results = tmp_path / "out"

    def compute(exp, dataset, columns, root, scratch, *, strict):
        assert strict
        if dataset == "ds_one" and failure == "exception":
            raise RuntimeError("crash")
        return {columns[0]: dict(value=0 if dataset == "ds_two" else None,
                                 seconds=1, peak_memory_mib=None)}

    monkeypatch.setattr("experiment_runner.worker.compute_measurement", compute)
    for key, code in zip(row["slots"], [1, 0], strict=True):
        assert main(["worker", exp.id, "--measurement-id", key,
                     "--results-dir", str(results)], root=tmp_path) == code
    assert len(list(results.glob("*.html"))) == 2
    assert len(list(results.rglob("*.json"))) == 2
    cells = collect_cells(exp, results)
    assert cells["ds_two", "fake-measure"]["value"] == 0
    assert (cells["ds_one", "fake-measure"] or {}).get("value") is None
