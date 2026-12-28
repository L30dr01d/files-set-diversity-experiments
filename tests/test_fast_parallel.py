from pathlib import Path

import pytest

from experiment_runner import cli, worker
from experiment_runner.config import Experiment, load_config
from experiment_runner.measurements import ci_measurements, measurements
from experiment_runner.plotly_figures import build_figure
from experiment_runner.results import collect_cells, write_cell

EXP = Experiment("fast", "coverage_with_filter_fast", "FAST", ("ds",), (), parallelize=True)
CELL = ("ds", "coverage")


def test_fast_matrix():
    experiments = load_config(Path(__file__).resolve().parents[1])
    ids = [e.id for e in experiments if e.type == EXP.type]
    jobs = cli.matrix_payload(experiments, ids)["include"]
    assert [row["experiment_id"] for row in jobs] == [*ids[:3], *([ids[3]] * 6)]
    parts = [key.split("part=")[1] for row in jobs[3:] for key in row["slots"]]
    assert sorted(parts) == sorted([*(f"draw-{i}" for i in range(1, 11)), "adequacy"])
    assert len(measurements(EXP)) == 1


def sample(part):
    if part == "adequacy":
        return dict(dataset_size=2, adequacy={
            tool: {goal: [1] * 10 for goal in ("line", "mcdc", "joint")}
            for tool in ("iverilog", "verilator", "both")
        })
    i = int(part.split("-")[1])
    return dict(dataset_size=2, budgets={
        tool: {pct: [dict(line=i, mcdc=2)] for pct in ("100", "75", "50", "25")}
        for tool in ("iverilog", "verilator")
    })


def test_workers_and_gallery(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "load_config", lambda root: [EXP])
    monkeypatch.setattr(worker, "run_coverage_with_filter_fast",
                        lambda *args, part, **kwargs: sample(part))
    previews = []
    monkeypatch.setattr("plotly.graph_objects.Figure.write_html",
                        lambda fig, path, **kwargs: previews.append((path.name, fig)))
    jobs = list(ci_measurements(EXP))
    assert len(jobs) == 11
    for job in reversed(jobs):
        assert cli.main(["worker", job.id, "--results-dir", str(tmp_path)]) == 0
        name, fig = previews[-1]
        assert name == f"{job.id}.html"
        assert sum(bool(t.y) for t in fig.data) == (9 if job == jobs[-1] else 16)
    data = collect_cells(EXP, tmp_path)[CELL]
    assert set(data) == {"budgets", "adequacy", "dataset_size"}
    assert data["adequacy"] == sample("adequacy")["adequacy"]
    for budgets in data["budgets"].values():
        for draws in budgets.values():
            assert [v["line"] for v in draws] == list(range(1, 11))
    directory = tmp_path / "whole"
    write_cell(directory, EXP, measurements(EXP)[0], *CELL, data)
    assert collect_cells(EXP, directory)[CELL] == data


def test_partial_and_duplicate_downloads(tmp_path):
    jobs = list(ci_measurements(EXP))
    assert len(jobs) == 11
    assert "11 missing" in build_figure(EXP, collect_cells(EXP, tmp_path)).layout.title.text

    def save(directory, job, value):
        write_cell(tmp_path / directory, EXP, job, "ds", job.columns[0], value)

    save("a", jobs[0], sample("draw-1"))
    save("b", jobs[0], sample("draw-1"))
    save("c", jobs[-1], None)
    cells = collect_cells(EXP, tmp_path)
    assert cells[CELL]["budgets"] == sample("draw-1")["budgets"]
    fig = build_figure(EXP, cells)
    assert "10 missing" in fig.layout.title.text
    assert sum(bool(t.y) for t in fig.data) == 16
    save("b", jobs[0], sample("draw-2"))
    with pytest.raises(ValueError, match="conflicting"):
        collect_cells(EXP, tmp_path)
    save("b", jobs[0], sample("draw-1"))
    save("c", jobs[-1], dict(sample("adequacy"), dataset_size=3))
    with pytest.raises(ValueError, match="size"):
        collect_cells(EXP, tmp_path)
    broken = sample("adequacy")
    broken["adequacy"]["both"]["joint"].pop()
    save("c", jobs[-1], broken)
    with pytest.raises(ValueError, match="invalid payload"):
        collect_cells(EXP, tmp_path)


def test_strict_adequacy_distinguishes_timeout_from_empty_profile(tmp_path, monkeypatch):
    from experiment_runner import coverage_with_filter_fast as fast
    from experiment_runner.measurements import measurement_index

    monkeypatch.setattr(cli, "load_config", lambda root: [EXP])
    monkeypatch.setattr(fast, "ensure_analyzers", lambda: None)
    directory = tmp_path / "datasets/ds"
    directory.mkdir(parents=True)
    (directory / "test.sv").write_text("module test; endmodule")
    key = next(k for k in measurement_index(EXP) if k.endswith("part=adequacy"))
    args = ["worker", EXP.id, "--measurement-id", key, "--results-dir", str(tmp_path / "results")]
    monkeypatch.setattr(fast, "call_timed", lambda *a, **kw: None)
    assert cli.main(args, root=tmp_path) == 1
    empty = tmp_path / "profile"
    empty.touch()
    monkeypatch.setattr(fast, "call_timed", lambda *a, **kw: empty)
    assert cli.main(args, root=tmp_path) == 0
