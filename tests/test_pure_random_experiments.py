from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from experiment_runner import pure_random
from experiment_runner.config import load_experiments
from experiment_runner.plotly_figures import build_figure
from experiment_runner.results import validate_payload


def test_reports_share_subsets(tmp_path, monkeypatch):
    experiments = load_experiments(Path(__file__).parents[1] / "experiments.json")
    dataset = "001_random_sv_50"
    folder = tmp_path / "datasets" / dataset
    folder.mkdir(parents=True)
    for name in "edcba":
        (folder / f"{name}.sv").touch()
    monkeypatch.setattr(pure_random, "ensure_analyzers", lambda: None)
    monkeypatch.setattr(pure_random, "collect_matches", lambda tool, paths, dest: {p: [p.name, "common"] for p in paths})
    monkeypatch.setattr(pure_random, "default_run_set", lambda *args: {"line": 10, "mcdc": 5})
    score = Mock(return_value=(0.8, 0.1))
    monkeypatch.setattr(pure_random, "panhard_values", score)
    monkeypatch.setattr(pure_random, "measure_dataset", lambda folder, **kw: {"value": len(list(folder.iterdir()))})
    signatures = []
    for exp in [e for e in experiments if e.type.endswith("pure_random")]:
        exp = replace(exp, datasets=(dataset,))
        score.reset_mock()
        data = pure_random.run_dataset(exp, dataset, tmp_path, tmp_path)
        assert [s["remaining_count"] for s in data["steps"]] == [5, 4, 3, 2]
        signatures.append([s["subset_digest"] for s in data["steps"]])
        columns = exp.tools or ("coverage",)
        for column in columns:
            validate_payload(exp, column, data)
        fig = build_figure(exp, {(dataset, col): data for col in columns})
        assert all(shape.name != "first panhard decrease" for shape in fig.layout.shapes)
        if exp.type.startswith("coverage"):
            score.assert_not_called()
            assert all(set(step) == {"remaining_count", "subset_digest", "coverage"} for step in data["steps"])
            assert [list(t.y) for t in fig.data] == [[10] * 4] * 2 + [[5] * 4] * 2
            assert all(list(t.x) == [5, 4, 3, 2] for t in fig.data)
            assert not fig.layout.shapes
        if exp.type.startswith("issues"):
            assert len(fig.data) == 18
            assert data["steps"][-1]["issues"]["iverilog"]["unique"] == 3
        if exp.type.startswith("score"):
            assert set(data["steps"][0]["measures"]) == set(columns)
    assert len(signatures) == 3 and signatures[0] == signatures[1] == signatures[2]


def test_panhard_scores_resolved_files(tmp_path, monkeypatch):
    target = tmp_path / "source.sv"
    target.touch()
    alias = tmp_path / "alias.sv"
    alias.symlink_to(target)

    def rank(paths, *, ranking):
        assert paths == [target.resolve()]
        return 0.6, 0.1, []

    monkeypatch.setattr(pure_random, "rank_set", rank)
    assert pure_random._score_and_residual([alias]) == (0.6, 0.1)


def test_seeded_checkpoints_resume(tmp_path, monkeypatch):
    from experiment_runner.measurements import measurements
    from experiment_runner.results import collect_cells, subset_digest, write_cell
    from experiment_runner.worker import run_worker

    exp = next(e for e in load_experiments(Path("experiments.json")) if e.type == "score_for_pure_random")
    job = measurements(exp)[0]
    folder = tmp_path / "datasets" / job.datasets[0]
    folder.mkdir(parents=True)
    for name in ("a.sv", "b.sv"):
        (folder / name).touch()
    digest = subset_digest(folder.iterdir())
    calls = []

    def measure(exp, dataset, root, scratch, *, seed, matches=None):
        calls.append(seed)
        if seed == 5 and calls.count(5) == 1:
            raise RuntimeError("interrupted")
        return {"seed": seed, "stop_count": 2, "steps": [
            {"remaining_count": 2, "subset_digest": digest,
             "measures": {t: {"value": 1, "residual": 0} for t in exp.tools}}
        ]}

    # A legacy seed can survive in only one report column after interruption.
    legacy = measure(exp, job.datasets[0], tmp_path, tmp_path, seed=0)
    write_cell(tmp_path, exp, job, job.datasets[0], job.columns[0], legacy)
    calls.clear()
    monkeypatch.setattr(pure_random, "run_dataset", measure)
    import pytest
    with pytest.raises(RuntimeError, match="interrupted"):
        run_worker(exp, job, tmp_path, tmp_path)
    run_worker(exp, job, tmp_path, tmp_path)
    data = collect_cells(exp, tmp_path)[next(job.cells())]
    assert [r["seed"] for r in data["runs"]] == list(range(10))
    assert calls == [1, 2, 3, 4, 5, 5, 6, 7, 8, 9]
    (folder / "a.sv").rename(folder / "c.sv")
    with pytest.raises(ValueError, match="initial set"):
        run_worker(exp, job, tmp_path, tmp_path)


def test_random_score_landmark_ranges():
    exp = next(e for e in load_experiments(Path("experiments.json")) if e.type == "score_for_pure_random")
    runs = []
    for seed, values in enumerate(([2, 1, 0], [1, 2, 0])):
        runs.append(dict(seed=seed, steps=[dict(remaining_count=4-i, measures={
            tool: dict(value=v, residual=0) for tool in exp.tools
        }) for i, v in enumerate(values)]))
    fig = build_figure(exp, {(exp.datasets[0], col): {"runs": runs} for col in exp.tools})
    assert {s.name: (s.x0, s.x1) for s in fig.layout.shapes if s.type == "rect"} == {
        "first panhard decrease": (2, 3), "first levassor decrease": (2, 3),
        "Maximum Panhard + residual": (3, 4),
    }
    assert sorted(s.x0 for s in fig.layout.shapes if s.type == "line") == [2.5, 2.5, 3.5]
    assert sum(s.showlegend for s in fig.layout.shapes) == 3
    low, high, middle = fig.data[:3]
    assert high.fill == "tonexty"
    assert list(middle.y) == [1.5, 1.5, 0]
    assert middle.line.color == high.line.color == low.line.color
    assert middle.line.width > high.line.width
    for trace in (low, high, middle):
        assert list(trace.customdata[0][:3]) == [1, 1.5, 2]
        assert "Median %{customdata[4]}" in trace.hovertemplate
        assert trace.customdata[0][4] == "1.5"


def test_random_score_gaps_and_collapsed_peak():
    exp = next(e for e in load_experiments(Path("experiments.json")) if e.type == "score_for_pure_random")
    runs = [dict(seed=seed, steps=[dict(remaining_count=4-i, measures={
        tool: dict(value=v, residual=0) for tool in exp.tools
    }) for i, v in enumerate(values)]) for seed, values in enumerate(([2, None, 2], [2, None, None]))]
    fig = build_figure(exp, {(exp.datasets[0], col): {"runs": runs} for col in exp.tools})
    assert [(s.name, s.type, s.x0) for s in fig.layout.shapes] == [("Maximum Panhard + residual", "line", 4)]
    traces = [t for t in fig.data if t.name == exp.tools[0]]
    assert [list(t.x) for t in traces] == [[4]] * 3 + [[2]] * 3
    assert list(traces[-1].y) == [2]
    assert "Contributing runs: 1" in traces[-1].text[0]
    assert {t.legendgroup for t in traces} == {exp.tools[0]}
    assert sum(t.showlegend for t in traces) == 1


def test_random_issue_median_combines_tools_before_aggregation():
    exp = next(e for e in load_experiments(Path("experiments.json")) if e.type == "issues_after_filter_pure_random")
    runs = []
    for seed, (a, b) in enumerate([(9, 1), (1, 7), (2, 2)]):
        issues = {"iverilog": dict(total=a, unique=a), "verilator": dict(total=b, unique=b)}
        runs.append(dict(seed=seed, steps=[dict(remaining_count=n, issues=issues) for n in (4, 3)]))
    fig = build_figure(exp, {(exp.datasets[0], col): {"runs": runs} for col in (exp.tools or ("coverage",))})
    assert not fig.layout.shapes
    assert fig.layout.xaxis.ticksuffix == "%"
    assert list(fig.data[2].x) == [100, 75]
    assert list(fig.data[2].y) == [8, 8]
    assert list(fig.data[11].y) == [8, 8]


def test_seeded_checkpoints_require_the_same_initial_set():
    import pytest
    from experiment_runner.results import merge_runs

    def draw(seed, count, digest):
        return dict(seed=seed, steps=[dict(remaining_count=count, subset_digest=digest)])

    for run in (draw(1, 4, "abc"), draw(1, 5, "xyz")):
        with pytest.raises(ValueError, match="initial set"):
            merge_runs(draw(0, 5, "abc"), {"runs": [run]})


def test_score_seed_jobs_aggregate_without_overwriting_other_draws(tmp_path, monkeypatch):
    from experiment_runner.cli import matrix_payload
    from experiment_runner.measurements import ci_measurements
    from experiment_runner.results import collect_cells, subset_digest
    from experiment_runner.worker import run_worker

    exp = next(e for e in load_experiments(Path("experiments.json")) if e.type == "score_for_pure_random")
    exp = replace(exp, datasets=("suite",), options={"seed": -2})
    jobs = list(ci_measurements(exp))
    rows = matrix_payload([exp])["include"]
    assert [job.seed for job in jobs] == list(range(-2, 8))
    assert len({row["id"] for row in rows}) == 5
    assert len({key for row in rows for key in row["slots"]}) == 10
    folder = tmp_path / "datasets/suite"
    folder.mkdir(parents=True)
    for name in ("a.sv", "b.sv"):
        (folder / name).touch()

    measured = []
    def draw(exp, dataset, root, scratch, *, seed, matches=None):
        measured.append(seed)
        return dict(seed=seed, stop_count=2, steps=[dict(
            remaining_count=2, subset_digest=subset_digest(folder.iterdir()),
            measures={t: dict(value=1, residual=.1) for t in exp.tools},
        )])

    monkeypatch.setattr(pure_random, "run_dataset", draw)
    for job in [jobs[1], jobs[0], jobs[1]]:
        run_worker(exp, job, tmp_path, tmp_path)
    assert measured == [-1, -2]
    for data in collect_cells(exp, tmp_path).values():
        assert [r["seed"] for r in data["runs"]] == [-2, -1]

    from experiment_runner import cli

    measured.clear()
    monkeypatch.setattr(cli, "load_config", lambda root: [replace(exp, parallelize=False)])
    for _ in range(2):
        assert cli.main(["worker", exp.id, "--results-dir", str(tmp_path / "grouped")], root=tmp_path) == 0
    assert measured == list(range(-2, 8))


def test_remeasured_seed_keeps_one_draw_when_only_runtime_varies():
    from copy import deepcopy
    import pytest
    from experiment_runner.results import merge_runs

    draw = dict(seed=0, steps=[dict(remaining_count=2, subset_digest="ab", measures={
        "ncd1-measure": dict(value=1.5, seconds=0.1, peak_memory_mib=2)
    })])
    other = deepcopy(draw)
    measurement = other["steps"][0]["measures"]["ncd1-measure"]
    measurement.update(seconds=0.2, peak_memory_mib=3)
    assert merge_runs(draw, other) == {"runs": [draw]}
    measurement["value"] = 0.9
    with pytest.raises(ValueError, match="conflicting result"):
        merge_runs(draw, other)


def test_adjusted_envelope():
    exp = next(e for e in load_experiments(Path("experiments.json")) if e.type == "score_for_pure_random")
    runs = [dict(seed=i, steps=[dict(remaining_count=n, measures={
        tool: dict(value=.5, residual=r) for tool in exp.tools
    }) for n, r in zip([3, 2], [initial, .25])]) for i, initial in enumerate([.125, .5, None])]
    fig = build_figure(exp, {(exp.datasets[0], col): {"runs": runs} for col in exp.tools})
    dashed = [t for t in fig.data if t.line.dash == "dash"]
    assert len(dashed) == 6
    assert [t.name for t in dashed[:3]] == ["Residual"] * 3
    assert [list(t.y) for t in dashed[3:]] == [[.5, .25], [.5, .625], [.5, .4375]]
    assert dashed[3].line.color != dashed[0].line.color
