from pathlib import Path
import json

import pytest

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
        runtime_clusters=[
            dict(datasets=["a", "b"], tools=["first-measure"]),
            dict(datasets=["b"], tools=["second-measure"]),
        ],
    )


def test_pilot_and_matrix_bounds():
    experiments = load_config(Path(__file__).resolve().parents[1])
    pilot = next(e for e in experiments if e.id == "16_deptycheck")
    assert len({cell for cluster in pilot.clusters for cell in cluster.cells()}) == 60
    assert len(pilot.datasets) == 30
    assert pilot.tools == ("panhard-measure", "levassor-measure")
    assert (
        sum(
            r.get("experiment_id") == pilot.id
            for r in matrix_payload(experiments)["include"]
        )
        == (0 if pilot.disable_reason else len(pilot.clusters))
    )


def test_overlap_and_sparse_plan():
    entry = ordinary()
    entry["runtime_clusters"][1]["tools"].append("first-measure")
    with pytest.raises(ConfigError, match="overlapping"):
        parse_config(dict(experiments=[entry]))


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

    def measure(exp, dataset, column, root, scratch):
        calls.append((dataset, column))
        if dataset == "b" and column == "first-measure":
            raise TimeoutError()
        return {"value": 0, "seconds": 3, "peak_memory_mib": 1}

    monkeypatch.setattr(worker, "compute_cell", measure)
    results = tmp_path / "results"

    def run(*args):
        assert main(list(map(str, args)), root=tmp_path) == 0

    run("worker", "demo--1", "--results-dir", results)
    preview = (results / "demo--1.html").read_text()
    assert "first-measure" in preview and "second-measure" not in preview
    assert "1 missing executions" in preview
    assert '<script src="plotly.min.js"' not in preview
    exp = load_config(tmp_path)[0]
    cells = collect_cells(exp, results)
    assert cells["b", "second-measure"] is None and cells["b", "first-measure"] is None
    assert ("a", "second-measure") not in cells and cells["a", "first-measure"][
        "value"
    ] == 0
    run("aggregate", "--results-dir", results, "--output-dir", tmp_path / "partial")
    assert (tmp_path / "partial/demo.html").is_file()
    from xml.etree import ElementTree
    svg = ElementTree.parse(tmp_path / "partial/demo.svg")
    assert "Demo" in "".join(svg.getroot().itertext())
    run("worker", "demo--2", "--results-dir", results)
    preview = (results / "demo--2.html").read_text()
    assert "second-measure" in preview and "first-measure" not in preview
    assert "0 missing executions" in preview
    figure = build_figure(exp, collect_cells(exp, results))
    assert figure.layout.updatemenus[0].buttons[1].args[0]["yaxis.range"] == [0, 1]
    assert figure.data[0].text == "0" and not figure.data[1].text
    assert all(t.type == "bar" for t in figure.data)
    assert [list(t.y) for t in figure.data] == [[0], [None], [0]]
    assert calls == [
        ("a", "first-measure"),
        ("b", "first-measure"),
        ("b", "second-measure"),
    ]
    run("run", "demo")
    assert calls[:3] == calls[3:]
    assert (tmp_path / "output/demo.html").is_file()


@pytest.mark.parametrize(
    "kind",
    [
        "score_for_fastr",
        "score_for_random_filter",
        "score_for_panhard",
        "coverage_with_filter",
        "coverage_with_filter_panhard",
        "measure_per_set",
    ],
)
def test_all_missing_family(tmp_path, kind):
    entry = ordinary()
    if kind.endswith("_panhard"):
        entry["options"] = {"ranking": "rni"}
    entry["type"] = kind
    entry["runtime_clusters"] = [{"datasets": ["a"]}]
    if kind == "score_for_fastr":
        entry["runtime_clusters"][0]["tools"] = ["FAST++"]
        entry["scorers"] = ["x"]
    elif not kind.startswith("coverage_"):
        entry["runtime_clusters"][0]["tools"] = ["x"]
    exp = parse_config(dict(experiments=[entry]))[0]
    assert build_figure(exp, collect_cells(exp, tmp_path)).layout.title.text.endswith(
        "1 missing executions"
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
    lo, hi = fig.layout.yaxis.range
    assert lo < 0.2 and 0.5 < hi < 0.7
    assert [(s.name, s.x0) for s in fig.layout.shapes] == [("Maximum Panhard + residual", 2), ("first panhard decrease", 2)]


def test_configuration_failure_fails_worker(tmp_path, monkeypatch):
    exp = parse_config(dict(experiments=[ordinary()]))[0]

    def broken(*args):
        raise ConfigError("missing tool")

    monkeypatch.setattr(worker, "compute_cell", broken)
    with pytest.raises(ConfigError, match="missing tool"):
        worker.run_worker(exp, 0, tmp_path, tmp_path)


def test_files_kept_ranges_use_percentages():
    from experiment_runner.config import execution_plan, Experiment
    from experiment_runner.coverage_with_filter import PLOT_ROWS

    exp = execution_plan(Experiment("coverage", "coverage_with_filter", "Coverage", ("data",), ()))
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

def test_random_filter_measure_can_be_outside_cluster_tools():
    entry = ordinary()
    entry.update(type="score_for_random_filter", filter_tool="levassor-measure")
    exp = parse_config(dict(experiments=[entry]))[0]
    step = dict(remaining_count=1, remaining_pct=100, measures={
        tool: {"value": 0.5} for tool in ("levassor-measure", "first-measure")
    })
    fig = build_figure(exp, {("a", "first-measure"): {"runs": [{"steps": [step]}]}})
    assert fig.data[0].marker.color == "#ff7f0e"


def test_coverage_residual_peak_and_analyzer_colors():
    entry = ordinary()
    entry.update(type="coverage_with_filter_panhard", options={"ranking": "rni"}, runtime_clusters=[{"datasets": ["a"]}])
    exp = parse_config(dict(experiments=[entry]))[0]
    steps = [dict(remaining_count=n, score=(1 if n == 8 else .5), residual=r,
                  coverage={t: dict(line=75, mcdc=50) for t in ("iverilog", "verilator")})
             for n, r in [(8, -.1), (6, .3), (4, .3)]]
    fig = build_figure(exp, {(d, "coverage"): dict(stop_count=8, steps=steps) for d in ("a", "b")})
    residuals = [t for t in fig.data if t.name == "Residual"]
    assert [t.showlegend for t in residuals] == [True, False]
    assert [(s.x0, s.name) for s in fig.layout.shapes[:2]] == [(8, "Maximum Panhard + residual"), (8, "first panhard decrease")]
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
    monkeypatch.setattr(plotly_figures, "collect_cells", lambda *_: {("a", "first-measure"): {"value": 0}})
    def fail_export(*args, **kwargs):
        raise RuntimeError("export failed")
    monkeypatch.setattr(Figure, "to_image", fail_export)
    with pytest.raises(RuntimeError, match="export failed"):
        plotly_figures.render(exp, tmp_path, tmp_path)


def test_transposed_coverage_blocks_keep_dataset_values():
    from experiment_runner.config import Experiment
    exp = Experiment("grid", "coverage_with_filter", "Grid", ("a", "b"), ())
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
        levassor: {"value": value}, "panhard-measure": {"value": .5, "residual": .1}
    }) for n, value in [(5, .6), (4, None), (3, .3), (2, .2), (1, .1)]]
    fig = build_figure(exp, {("suite", levassor): dict(steps=steps, stop_count=4)})
    traces = {trace.name: trace for trace in fig.data}
    lines = {shape.name: shape for shape in fig.layout.shapes}
    decrease = lines["first levassor decrease"]
    assert (decrease.x0, decrease.line.color, decrease.line.dash) == (2, traces[levassor].line.color, "dash")
    assert lines["first panhard decrease"].line.color == traces["panhard-measure"].line.color
    assert lines["Maximum Panhard + residual"].line.color == traces["Residual"].line.color
    assert (traces["Residual"].mode, traces["Residual"].line.dash) == ("lines", "dash")
