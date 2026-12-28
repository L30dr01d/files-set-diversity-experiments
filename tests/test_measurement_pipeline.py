from pathlib import Path
import json

import pytest

from experiment_runner.measurements import measurements
from experiment_runner import worker
from experiment_runner.cli import main, matrix_payload
from experiment_runner.config import ConfigError, load_config, parse_config
from experiment_runner.plotly_figures import build_figure
from experiment_runner.results import collect_cells


def ordinary():
    return dict(
        id="demo",
        title="Demo",
        type="score_per_measure",
        datasets=["a", "b"], tools=["first-measure", "second-measure"],
    )


def test_pilot_and_matrix_bounds():
    experiments = load_config(Path(__file__).resolve().parents[1])
    pilot = next(e for e in experiments if e.id == "16_deptycheck")
    assert len(measurements(pilot)) == 60
    assert matrix_payload(experiments, [pilot.id]) == {"include": []}


def test_split_partial_and_local(tmp_path, monkeypatch):
    config = dict(experiments=[ordinary()])
    (tmp_path / "experiments.json").write_text(json.dumps(config))
    for folder in (
        "datasets/a",
        "datasets/b",
        "tools/first-measure",
        "tools/second-measure",
    ):
        (tmp_path / folder).mkdir(parents=True)
    calls = []

    def measure(exp, dataset, columns, root, scratch):
        column, = columns
        calls.append((dataset, column))
        if dataset == "b" and column == "first-measure":
            raise TimeoutError()
        return {column: {"value": 0, "seconds": 3, "peak_memory_mib": 1}}

    monkeypatch.setattr(worker, "compute_measurement", measure)
    results = tmp_path / "results"

    def run(*args):
        assert main(list(map(str, args)), root=tmp_path) == 0

    run("worker", "demo.1", "--results-dir", results)
    preview = (results / "demo.1.html").read_text()
    assert "first-measure" in preview and "second-measure" not in preview
    assert "0 missing executions" in preview
    assert '<script src="plotly.min.js"' not in preview
    exp = load_config(tmp_path)[0]
    cells = collect_cells(exp, results)
    assert cells["b", "second-measure"] is None and cells["b", "first-measure"] is None
    assert cells["a", "second-measure"] is None and cells["a", "first-measure"][
        "value"
    ] == 0
    run("aggregate", "--results-dir", results, "--output-dir", tmp_path / "partial")
    assert (tmp_path / "partial/demo.html").is_file()
    from xml.etree import ElementTree
    svg = ElementTree.parse(tmp_path / "partial/demo.svg")
    assert "Demo" in "".join(svg.getroot().itertext())
    run("worker", "demo.2", "--results-dir", results)
    preview = (results / "demo.2.html").read_text()
    assert "second-measure" in preview and "first-measure" not in preview
    assert "0 missing executions" in preview
    figure = build_figure(exp, collect_cells(exp, results))
    assert figure.layout.updatemenus[0].buttons[1].args[0]["yaxis.range"] == [0, 1]
    assert figure.data[0].text == "0" and not figure.data[1].text
    assert all(t.type == "bar" for t in figure.data)
    assert [list(t.y) for t in figure.data] == [[0], [None], [0], [None]]
    run("worker", "demo.3", "--results-dir", results)
    assert "1 missing executions" in (results / "demo.3.html").read_text()
    run("run", "demo")
    assert calls[-4:] == [(d, t) for d in exp.datasets for t in exp.tools]
    assert (tmp_path / "output/demo.html").is_file()


@pytest.mark.parametrize(
    "kind",
    [
        "score_for_fastr",
        "score_for_random_filter",
        "score_for_panhard",
        "coverage_with_filter_fast",
        "coverage_with_filter_panhard",
        "measure_per_set",
    ],
)
def test_all_missing_family(tmp_path, kind):
    entry = ordinary()
    if kind.endswith("_panhard"):
        entry["options"] = {"ranking": "rni"}
    entry["type"] = kind
    entry["datasets"] = ["a"]
    entry["tools"] = [] if kind.startswith("coverage_") else ["x"]
    exp = parse_config(dict(experiments=[entry]))[0]
    assert build_figure(exp, collect_cells(exp, tmp_path)).layout.title.text.endswith(
        f"{2 if kind == 'score_for_fastr' else 1} missing executions"
    )


def test_random_distributions_and_subset_alignment():
    e = ordinary()
    e["type"] = "score_for_random_filter"
    exp = parse_config(dict(experiments=[e]))[0]

    def trace(tool, fingerprint):
        step = dict(
            remaining_count=3,
            remaining_pct=75,
            subset_digest=fingerprint,
            measures={"first-measure": {"value": 0.5}, tool: {"value": 0.5}},
        )
        return {"runs": [{"seed": 1, "steps": [step, step]}]}

    cells = {
        ("b", "first-measure"): trace("first-measure", "same"),
        ("b", "second-measure"): trace("second-measure", "same"),
    }
    fig = build_figure(exp, cells)
    assert [t.type for t in fig.data] == ["box", "box"]
    assert list(fig.data[0].y) == [0.5] and "n=1" in fig.data[0].x[0]
    cells["b", "second-measure"] = trace("second-measure", "different")
    with pytest.raises(ValueError, match="trace"):
        build_figure(exp, cells)


def test_panhard_fit_includes_residual():
    entry = ordinary()
    entry.update(type="score_for_panhard", options={"ranking": "dpi"})
    exp = parse_config(dict(experiments=[entry]))[0]
    step = dict(
        remaining_count=2,
        subset_digest="same",
        measures={
            "panhard-measure": {"value": 0.5, "residual": 0.2},
            "first-measure": {"value": 0.5},
        },
    )
    fig = build_figure(
        exp, {("a", "first-measure"): {"steps": [step], "stop_count": 2}}
    )
    assert fig.layout.yaxis.range == (0, 1)
    lo, hi = fig.layout.updatemenus[0].buttons[0].args[0]["yaxis.range"]
    assert lo < 0.2 and 0.5 < hi < 0.7
    assert [(s.name, s.x0) for s in fig.layout.shapes] == [("Maximum Panhard + residual", 2)]


def test_configuration_failure_fails_worker(tmp_path, monkeypatch):
    exp = parse_config(dict(experiments=[ordinary()]))[0]

    def broken(*args):
        raise ConfigError("missing tool")

    monkeypatch.setattr(worker, "compute_measurement", broken)
    with pytest.raises(ConfigError, match="missing tool"):
        worker.run_worker(exp, measurements(exp)[0], tmp_path, tmp_path)


def test_files_kept_ranges_use_percentages():
    from experiment_runner.config import Experiment
    from experiment_runner.coverage_with_filter_fast import PLOT_ROWS

    exp = Experiment("coverage", "coverage_with_filter_fast", "Coverage", ("data",), ())
    data = {
        "dataset_size": 200,
        "budgets": {},
        "adequacy": {tool: {metric: [80, 90] for metric in ("line", "mcdc", "joint")}
                     for tool, _, _ in PLOT_ROWS},
    }
    fig = build_figure(exp, {("data", "coverage"): data})
    assert len(fig.layout.updatemenus) == 7
    assert fig.layout.xaxis5.domain == fig.layout.xaxis3.domain == fig.layout.xaxis.domain
    assert fig.layout.xaxis7.domain[0] > fig.layout.xaxis6.domain[0]
    box = next(t for t in fig.data if t.x == ("Line",))
    assert (box.lowerfence, box.mean, box.upperfence) == ((40,), (42.5,), (45,))
    axis = next(key for key in fig.layout if key.startswith("yaxis")
                and fig.layout[key].title.text == "Files kept (%)")
    menus = fig.layout.updatemenus
    assert all(len(menu.buttons[0].args[0]) == 1 for menu in menus)
    fit, full = next(menu.buttons for menu in menus if axis + ".range" in menu.buttons[0].args[0])
    assert full.args[0][axis + ".range"] == [0, 100]
    assert fit.args[0][axis + ".range"] == [39.75, 45.25]

def test_long_labels_get_extra_space_between_panels():
    exp = parse_config(dict(experiments=[ordinary()]))[0]
    def figure(dataset):
        return build_figure(exp, {(dataset, tool): {"value": 0} for tool in exp.tools})
    short = figure("a")
    label = "024_algos_15_tasks_1_variants_15"
    long = figure(label)
    assert long.layout.height > short.layout.height
    assert long.data[0].x == (label,)
    assert long.layout.barmode == "overlay"
    assert len(long.layout.updatemenus) == 2
    assert long.layout.updatemenus[1].buttons[1].args == ({"yaxis2.range": [0, 1]},)

def test_random_filter_uses_first_tool_color():
    entry = ordinary()
    entry.update(type="score_for_random_filter", tools=["levassor-measure", "first-measure"])
    exp = parse_config(dict(experiments=[entry]))[0]
    step = dict(remaining_count=1, remaining_pct=100, measures={
        tool: {"value": 0.5} for tool in ("levassor-measure", "first-measure")
    })
    fig = build_figure(exp, {("a", "first-measure"): {"runs": [{"steps": [step]}]}})
    assert fig.data[0].marker.color == "#ff7f0e"


def test_coverage_residual_peak_and_analyzer_colors():
    entry = ordinary()
    entry.update(type="coverage_with_filter_panhard", options={"ranking": "rni"}, datasets=["a"], tools=[])
    exp = parse_config(dict(experiments=[entry]))[0]
    steps = [dict(remaining_count=n, score=(1 if n == 8 else .5), residual=r,
                  coverage={t: dict(line=75, mcdc=50) for t in ("iverilog", "verilator")})
             for n, r in [(8, -.1), (6, .3), (4, .3)]]
    fig = build_figure(exp, {(d, "coverage"): dict(stop_count=8, steps=steps) for d in ("a", "b")})
    residuals = [t for t in fig.data if t.name == "Residual"]
    assert [t.showlegend for t in residuals] == [True, False]
    assert [(s.x0, s.name) for s in fig.layout.shapes[:2]] == [(8, "Maximum Panhard + residual"), (6, "first panhard decrease")]
    assert len([s for s in fig.layout.shapes if s.name == "Maximum Panhard + residual"]) == 10
    assert {t.name: t.marker.color for t in fig.data if t.type == "bar"} == {
        "Icarus": "#1f77b4", "Verilator": "#ff7f0e",
    }


def test_aggregate_removes_empty_preview_and_surfaces_export_error(tmp_path, monkeypatch):
    from experiment_runner import plotly_figures
    from plotly.graph_objects import Figure

    exp = parse_config(dict(experiments=[ordinary()]))[0]
    preview = tmp_path / "demo.svg"
    preview.write_text("stale")
    plotly_figures.render(exp, tmp_path, tmp_path)
    assert not preview.exists()
    monkeypatch.setattr(plotly_figures, "collect_cells", lambda *_, **kwargs: {("a", "first-measure"): {"value": 0}})
    def fail_export(*args, **kwargs):
        raise RuntimeError("export failed")
    monkeypatch.setattr(Figure, "to_image", fail_export)
    with pytest.raises(RuntimeError, match="export failed"):
        plotly_figures.render(exp, tmp_path, tmp_path)


def test_transposed_coverage_blocks_keep_dataset_values():
    from experiment_runner.config import Experiment
    exp = Experiment("grid", "coverage_with_filter_fast", "Grid", ("a", "b"), ())
    cells = {}
    for dataset, offset in (("a", 0), ("b", 50)):
        cells[dataset, "coverage"] = dict(dataset_size=100, adequacy={}, budgets={
            tool: {"100": [{"line": offset+i, "mcdc": offset+i+10}]}
            for i, tool in enumerate(("verilator", "iverilog"), 1)
        })
    figure = build_figure(exp, cells)
    traces = [t for t in figure.data if t.x == ("100%",)]
    assert [(t.xaxis, t.mean[0]) for t in traces] == [
        ("x", 1), ("x2", 2), ("x3", 11), ("x4", 12),
        ("x8", 51), ("x9", 52), ("x10", 61), ("x11", 62),
    ]


def test_levassor_marker_uses_remaining_count_and_trace_color():
    from experiment_runner.config import Experiment
    levassor = "levassor-measure"
    exp = Experiment("score", "score_for_panhard", "Score", ("suite",), (levassor,),
                     options={"ranking": "dpi"})
    steps = [dict(remaining_count=n, measures={
        levassor: {"value": value}, "panhard-measure": {"value": n / 10, "residual": .1}
    }) for n, value in [(5, .6), (4, None), (3, .3), (2, .2), (1, .1)]]
    fig = build_figure(exp, {("suite", levassor): dict(steps=steps, stop_count=4)})
    traces = {trace.name: trace for trace in fig.data}
    lines = {shape.name: shape for shape in fig.layout.shapes}
    decrease = lines["first levassor decrease"]
    assert (decrease.x0, decrease.line.color, decrease.line.dash) == (2, traces[levassor].line.color, "dash")
    assert lines["first panhard decrease"].line.color == traces["panhard-measure"].line.color
    assert lines["Maximum Panhard + residual"].line.color == traces["Residual"].line.color
    assert (traces["Residual"].mode, traces["Residual"].line.dash) == ("lines", "dash")


def test_stable_identity():
    from dataclasses import replace
    from experiment_runner.measurements import ci_measurements, measurement_id

    exp = parse_config(dict(experiments=[dict(ordinary(), type="score_for_panhard",
                                              options={"ranking": "dpi"})]))[0]

    def keys(e):
        return [measurement_id(e, job) for job in ci_measurements(e)]

    original = keys(exp)
    assert len(set(original)) == 20
    assert set(original) == set(keys(replace(exp, id="other", datasets=("b", "a"), tools=exp.tools[::-1])))
    assert set(original).isdisjoint(keys(replace(exp, options={"ranking": "rni"})))
    assert set(original).isdisjoint(keys(replace(exp, tools=("x",))))
    assert keys(replace(exp, tools=("x,y",))) != keys(replace(exp, tools=("x", "y")))
    primary = replace(exp, type="score_for_random_filter", options={})
    assert keys(primary) != keys(replace(primary, tools=primary.tools[::-1]))
    rows = matrix_payload([exp], estimates=dict.fromkeys(original, 300))["include"]
    assert sorted(len(row["slots"]) for row in rows) == [8, 12]
    assert rows == matrix_payload([replace(exp, datasets=("b", "a"))],
                                  estimates=dict.fromkeys(original, 300))["include"]


def test_active_batch_selection(tmp_path):
    from experiment_runner.results import write_cell

    exp = parse_config(dict(experiments=[ordinary()]))[0]
    job = measurements(exp)[0]
    for folder, score in [("cells-old", .1), ("cells-current", .9)]:
        write_cell(tmp_path / folder, exp, job, "a", "first-measure", dict(value=score))
    with pytest.raises(ValueError, match="conflicting"):
        collect_cells(exp, tmp_path)
    assert collect_cells(exp, tmp_path, batch_ids={"current"})["a", "first-measure"]["value"] == .9
    assert collect_cells(exp, tmp_path, batch_ids=set())["a", "first-measure"] is None


def test_aggregate_keeps_dedicated_results(tmp_path, monkeypatch):
    from dataclasses import replace
    from experiment_runner import cli
    exp = parse_config(dict(experiments=[ordinary()]))[0]
    mutations = replace(exp, id="campaign", type="mutations")
    monkeypatch.setattr(cli, "load_config", lambda root: [exp, mutations])
    calls = []
    monkeypatch.setattr(cli, "render", lambda e, *args, **kw: calls.append((e.id, kw)))
    args = ["aggregate", "--results-dir", str(tmp_path), "--output-dir", str(tmp_path)]
    assert main([*args, "--batch-ids", ""]) == 1
    assert not calls
    assert main([*args, "--batch-ids", '["one"]', "--batch-ids", '["two"]']) == 0
    assert calls == [("demo", {"batch_ids": {"one", "two"}}), ("campaign", {})]


def test_history_replans_from_named_steps(monkeypatch):
    from io import BytesIO
    import spreadem.history as history

    exp = parse_config(dict(experiments=[ordinary()]))[0]
    rows = matrix_payload([exp])["include"]
    assert len(rows) == 2
    steps = [dict(name="Measure " + key, status="completed", conclusion="success",
                  started_at="2026-12-01T00:00:00Z", completed_at="2026-12-01T00:05:00Z")
             for row in rows for key in row["slots"]]

    def fetch(request, timeout):
        assert request.get_header("Authorization") == "Bearer test"
        if "/workflows/experiments.yml/runs?" in request.full_url:
            data = {"workflow_runs": [dict(head_branch="master", id=5, run_number=1, status="completed")]}
        else:
            assert "/runs/5/attempts/1/jobs?" in request.full_url
            data = {"jobs": [{"steps": steps}]}
        return BytesIO(json.dumps(data).encode())

    for name, value in dict(TOKEN="test", REPOSITORY="org/repo", RUN_NUMBER="2",
                            REF_NAME="master", WORKFLOW_REF="org/repo/.github/workflows/experiments.yml@refs/heads/master").items():
        monkeypatch.setenv("GITHUB_" + name, value)
    monkeypatch.setattr(history, "urlopen", fetch)
    batch, = matrix_payload([exp], history=True)["include"]
    assert len(batch["slots"]) == 4
    assert batch["seconds"] == 1200
