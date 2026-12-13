import pytest

from experiment_runner.config import Experiment
from experiment_runner.issues_after_filter_panhard import run_issues_after_filter_panhard
from experiment_runner.plotly_figures import build_figure
from experiment_runner.results import validate_payload
from panhard_filter import FilterResult
from panhard_filter.filter import FilterStep


@pytest.mark.parametrize("ranking", ["dpi", "rni"])
def test_deterministic_issue_trace(tmp_path, monkeypatch, ranking):
    source = tmp_path / "datasets" / "suite"
    source.mkdir(parents=True)
    for name in ("a.sv", "b.sv", "c.sv", "notes.txt"):
        (source / name).touch()
    calls = []

    def filter_once(paths, *, dont_stop, ranking):
        calls.append((dont_stop, ranking))
        assert len(paths) == 3
        steps = [FilterStep(3, .9, tuple(paths), .1), FilterStep(2, .1, tuple(paths[:2]), .5)]
        return FilterResult(paths[:2], steps, 2)

    def matches(tool, paths, output_dir):
        return {p: ["same"] * (i + 1) for i, p in enumerate(paths)}

    monkeypatch.setattr("experiment_runner.score_for_panhard.call_timed", lambda fn, args, **kw: fn(*args))
    exp = Experiment("issues", "issues_after_filter_panhard", "Issues", ("suite",), (), options={"ranking": ranking})
    data = run_issues_after_filter_panhard(exp, tmp_path, output_dir=tmp_path,
                                           match_fn=matches, filter_fn=filter_once)
    assert calls == [(True, ranking)]
    validate_payload(exp, "coverage", data)
    with pytest.raises(ValueError, match="stop"):
        validate_payload(exp, "coverage", {**data, "stop_count": 9})
    fig = build_figure(exp, {("suite", "coverage"): data})
    both = [trace for trace in fig.data if trace.name == "Both tools"]
    assert [trace.y for trace in both] == [(12, 6), (2, 2)]
    assert [t.xaxis for t in fig.data if t.name in ("Panhard", "Residual")] == ["x", "x"]
    assert fig.layout.xaxis.domain == (0, 1)
    assert len(fig.layout.updatemenus) == 7
    assert all([button.label for button in menu.buttons] == ["Fit to data", "Fit to scale"]
               for menu in fig.layout.updatemenus)
    assert {shape.x0 for shape in fig.layout.shapes if shape.name.startswith("Maximum")} == {100}
    assert {shape.x0 for shape in fig.layout.shapes if shape.name == "first panhard decrease"} == {200 / 3}
    empty = build_figure(exp, {("suite", "coverage"): {"steps": None, "stop_count": None}})
    assert "1 missing" in empty.layout.title.text
