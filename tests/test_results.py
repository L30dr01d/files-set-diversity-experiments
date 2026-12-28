import pytest
from experiment_runner.config import Experiment
from experiment_runner.measurements import measurements
from experiment_runner.results import collect_cells, write_cell


def test_retry_missing_and_zero(tmp_path):
    exp = Experiment(
        "example",
        "score_per_measure",
        "Example",
        ("a", "b"),
        ("x",),
    )
    for attempt in ("first", "second"):
        write_cell(tmp_path / attempt, exp, measurements(exp)[0], "a", "x", {"value": 0})
    assert collect_cells(exp, tmp_path) == {("a", "x"): {"value": 0}, ("b", "x"): None}
    write_cell(tmp_path / "second", exp, measurements(exp)[0], "a", "x", {"value": 1})
    with pytest.raises(ValueError, match="conflicting"):
        collect_cells(exp, tmp_path)


def test_malformed_score_cannot_become_silent_gap(tmp_path):
    exp = Experiment(
        "x",
        "score_per_measure",
        "X",
        ("d",),
        ("t",),
    )
    write_cell(tmp_path, exp, measurements(exp)[0], "d", "t", {})
    with pytest.raises(ValueError, match="payload"):
        collect_cells(exp, tmp_path)


@pytest.mark.parametrize("kind", ["score_per_measure", "measure_per_set"])
def test_numbered_measurements_keep_historical_ids(tmp_path, kind):
    from experiment_runner.measurements import Measurement

    exp = Experiment("sets", kind, "Sets", ("a", "b"), ("levassor-measure", "levassor-v4"))
    for number, dataset, column in (
        (2, "a", "levassor-v3"), (3, "a", "levassor-v4"),
        (4, "b", "levassor-measure"), (6, "b", "levassor-v4"),
    ):
        job = Measurement(f"sets.{number}", (dataset,), (column,))
        write_cell(tmp_path, exp, job, dataset, column, {"value": number})

    assert collect_cells(exp, tmp_path) == {
        ("a", "levassor-measure"): None, ("a", "levassor-v4"): {"value": 3},
        ("b", "levassor-measure"): {"value": 4}, ("b", "levassor-v4"): {"value": 6},
    }
    assert [job.id for job in measurements(exp)] == ["sets.1", "sets.3", "sets.4", "sets.6"]
    wrong = Measurement("sets.3", ("b",), ("levassor-v4",))
    write_cell(tmp_path / "retry", exp, wrong, "b", "levassor-v4", {"value": 6})
    with pytest.raises(ValueError, match="coordinates"):
        collect_cells(exp, tmp_path)


@pytest.mark.parametrize("kind", ["score_for_pure_random", "score_for_panhard"])
def test_retired_column_survives_resume_without_entering_aggregate(tmp_path, kind):
    from dataclasses import replace
    from experiment_runner.measurements import ci_measurements
    from experiment_runner.worker import run_worker

    tools = ("panhard-measure", "levassor-measure", "poisson-measure", "ncd1-measure", "levassor-v4")
    exp = Experiment("filtered", kind, "Filtered", ("suite",), tools)
    job = next(ci_measurements(exp))
    old = replace(job, columns=(*tools[:-1], "levassor-v3", tools[-1]))
    readings = {name: dict(value=i, residual=0) for i, name in enumerate(old.columns)}
    run = dict(seed=0, steps=[dict(remaining_count=2, measures=readings)])
    payload = {"runs": [run]} if job.seed is not None else run
    for column in old.columns:
        write_cell(tmp_path, exp, old, "suite", column, payload)
    folder = tmp_path / exp.id
    retired = folder / f"{job.id}.4.json"
    active = folder / f"{job.id}.5.json"
    original = retired.read_bytes(), active.read_bytes()
    cells = collect_cells(exp, tmp_path)
    assert set(cells) == set(job.cells())
    data = cells["suite", "levassor-v4"]
    step = (data["runs"][0] if job.seed is not None else data)["steps"][0]
    assert step["measures"] == {name: readings[name] for name in tools}
    assert (retired.read_bytes(), active.read_bytes()) == original

    # A retry has the same active readings but lacks the retired measure.
    write_cell(tmp_path / "retry", exp, job, "suite", tools[0], data)
    assert collect_cells(exp, tmp_path) == cells

    if job.seed is not None:
        dataset = tmp_path / "datasets/suite"
        dataset.mkdir(parents=True)
        for name in ("a", "b"):
            (dataset / name).touch()
        active.unlink()
        run_worker(exp, job, tmp_path, tmp_path)
        assert retired.read_bytes() == original[0]
        assert active.exists()
        assert collect_cells(exp, tmp_path) == cells


def test_panhard_seed_resume_and_retry(tmp_path, monkeypatch):
    from experiment_runner import worker
    from experiment_runner.measurements import ci_measurements, measurements
    from experiment_runner.results import merge_runs

    exp = Experiment("ph", "score_for_panhard", "Score", ("suite",), ("levassor-measure",),
                     options={"ranking": "dpi"}, parallelize=True)
    jobs = list(ci_measurements(exp))
    assert [job.seed for job in jobs] == list(range(10))
    folder = tmp_path / "datasets/suite"
    folder.mkdir(parents=True)
    for name in ("a", "b"):
        (folder / name).touch()
    step = dict(remaining_count=2, measures={"panhard-measure": dict(value=.2, residual=.1),
                                            "levassor-measure": dict(value=.3)})
    trace = dict(steps=[step], stop_count=2, filter_seconds=1)
    column = exp.tools[0]
    write_cell(tmp_path, exp, measurements(exp)[0], "suite", column, trace)
    calls = []

    def score(*args, seed, **kwargs):
        calls.append(seed)
        if len(calls) == 2:
            return {"suite": dict(steps=None)}
        return {"suite": trace}

    monkeypatch.setattr(worker, "run_score_for_panhard", score)
    worker.run_worker(exp, jobs[2], tmp_path, tmp_path)
    with pytest.raises(TimeoutError):
        worker.run_worker(exp, jobs[3], tmp_path, tmp_path)
    for job in jobs[2:4]:
        worker.run_worker(exp, job, tmp_path, tmp_path)
    assert calls == [2, 3, 3]
    data = collect_cells(exp, tmp_path)["suite", column]
    assert [r["seed"] for r in data["runs"]] == [2, 3]
    assert merge_runs(data, dict(trace, seed=2, filter_seconds=2)) == data


def test_panhard_legacy_coordinates_after_dataset_removal(tmp_path):
    from dataclasses import replace
    from experiment_runner.measurements import ci_measurements

    old = Experiment("ph", "score_for_panhard", "Score", ("removed", "kept"), ("panhard-measure",))
    current = replace(old, datasets=("kept",), parallelize=True)
    trace = dict(steps=[dict(remaining_count=2, measures={"panhard-measure": dict(value=.1, residual=.2)})])
    for job in measurements(old):
        write_cell(tmp_path, old, job, job.datasets[0], old.tools[0], trace)
    assert collect_cells(current, tmp_path) == {("kept", old.tools[0]): None}
    seeded = next(ci_measurements(current))
    write_cell(tmp_path, current, seeded, "kept", old.tools[0], trace)
    with pytest.raises(ValueError, match="invalid payload"):
        collect_cells(current, tmp_path)


def test_failed_slot_preserves_results(tmp_path, monkeypatch):
    from experiment_runner import cli, worker
    from experiment_runner.measurements import measurement_index

    exp = Experiment("test", "score_for_panhard", "Title", ("suite",), ("levassor-measure",),
                     options={"ranking": "dpi"})
    monkeypatch.setattr(cli, "load_config", lambda root: [exp])
    folder = tmp_path / "datasets/suite"
    folder.mkdir(parents=True)
    for name in ("a", "b"):
        (folder / name).touch()
    calls = []

    def draw(*args, seed, **kwargs):
        calls.append(seed)
        value = None if len(calls) == 2 else 0
        return {"suite": dict(stop_count=2, steps=[dict(remaining_count=2, measures={
            "levassor-measure": dict(value=value, seconds=1),
            "panhard-measure": dict(value=.5, residual=0, seconds=None),
        })])}

    monkeypatch.setattr(worker, "run_score_for_panhard", draw)
    slots = list(measurement_index(exp))[:2]
    def run(index):
        return cli.main(["worker", exp.id, "--measurement-id", slots[index],
                         "--results-dir", str(tmp_path)], root=tmp_path)
    assert run(0) == 0
    assert run(1) == 1
    assert worker.completed_slots(exp, slots, tmp_path, tmp_path) == [0]
    assert run(1) == 0
    assert worker.completed_slots(exp, slots, tmp_path, tmp_path) == [0, 1]
    assert calls == [0, 1, 1]


def test_seed_timeout_writes_null_and_allows_retry(tmp_path, monkeypatch):
    import json
    from experiment_runner import worker
    from experiment_runner.measurements import ci_measurements

    exp = Experiment("ph", "score_for_panhard", "Score", ("suite",), ("panhard-measure",),
                     options={"ranking": "dpi"})
    job = next(ci_measurements(exp))
    trace = dict(steps=None)
    monkeypatch.setattr(worker, "run_score_for_panhard", lambda *a, **kw: {"suite": trace})
    with pytest.raises(TimeoutError):
        worker.run_worker(exp, job, tmp_path, tmp_path, strict=True)
    checkpoint, = (tmp_path / exp.id).glob("*.json")
    assert json.loads(checkpoint.read_text())["payload"] is None
    trace["steps"] = [dict(remaining_count=2, measures={"panhard-measure": dict(value=0, residual=0)})]
    worker.run_worker(exp, job, tmp_path, tmp_path, strict=True)
    assert json.loads(checkpoint.read_text())["payload"]["runs"][0]["seed"] == 0
