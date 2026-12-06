import pytest

from experiment_runner.config import Experiment
from experiment_runner.plotly_figures import build_figure


KIND = "timing_panhard_vs_fast_adequate"
EXP = Experiment("timing", KIND, "Timing", ("suite", "missing"), (), options={"ranking": "rni"})


@pytest.mark.parametrize("failure", [None, "profile", "selection"])
def test_timing_phases(tmp_path, monkeypatch, failure):
    from experiment_runner import timing_panhard_vs_fast_adequate as timing

    directory = tmp_path / "datasets" / "suite"
    directory.mkdir(parents=True)
    for name in ("a.sv", "b.sv", "README"):
        (directory / name).touch()
    events = []
    def panhard(paths, ranking):
        events.append(ranking)
        assert len(paths) == 2
        return object()
    def profiles(tool, paths, run_file, root, timeout):
        events.append(tool)
        path = tmp_path / "hits"
        path.write_text("Lfoo:1\nMbar\n")
        return [path, None] if failure == "profile" else [path] * len(paths)
    def filter_once(suite, whitebox):
        events.append("select")
        assert whitebox.read_text() == "Lfoo:1\nLfoo:1\n"
        return [] if failure == "selection" else [1]
    monkeypatch.setattr(timing, "timed_panhard_filter", panhard)
    monkeypatch.setattr(timing, "ensure_analyzers", lambda: events.append("build"))
    monkeypatch.setattr(timing, "_stored_profiles", profiles)
    monkeypatch.setattr(timing, "_default_adequate", filter_once)
    ticks = iter([1, 4, 10, 15, 17])
    def clock():
        events.append("clock")
        return next(ticks)
    data = timing.run_timing(EXP, "suite", tmp_path, tmp_path, clock=clock)
    from experiment_runner.results import validate_payload
    validate_payload(EXP, "coverage", data)
    if failure:
        assert data == dict(panhard_seconds=3, preparation_seconds=None, filter_seconds=None)
        return
    assert events == ["clock", "rni", "clock", "build", "clock", "verilator", "clock", "select", "clock"]
    assert data == dict(panhard_seconds=3, preparation_seconds=5, filter_seconds=2)


def test_grouped_timing_bars():
    data = dict(panhard_seconds=3, preparation_seconds=5, filter_seconds=2)
    fig = build_figure(EXP, {("missing", "coverage"): None, ("suite", "coverage"): data})
    panhard, preparation, selection = fig.data
    assert panhard.x == ("suite", "missing")
    assert [t.y for t in fig.data] == [(3, None), (5, None), (2, None)]
    assert preparation.offsetgroup == selection.offsetgroup != panhard.offsetgroup
    assert selection.text[0] == "7 s"


def test_configured_worker_and_checkpoint(tmp_path, monkeypatch):
    from pathlib import Path

    from experiment_runner.config import execution_plan, load_config
    from experiment_runner.results import collect_cells
    from experiment_runner.worker import run_worker

    root = Path(__file__).resolve().parents[1]
    exp = execution_plan(next(e for e in load_config(root) if e.type == KIND))
    datasets = ("001_random_sv_50", "018_duplicates_001_sv_100", "009_random_sv_150")
    assert exp.datasets == datasets
    calls = []

    def measure(experiment, dataset, root, scratch):
        calls.append((dataset, experiment.options["ranking"]))
        return dict(panhard_seconds=None, preparation_seconds=1, filter_seconds=0.1)

    monkeypatch.setattr("experiment_runner.timing_panhard_vs_fast_adequate.run_timing", measure)
    for index in range(len(exp.clusters)):
        run_worker(exp, index, root, tmp_path)
    assert calls == [(dataset, "rni") for dataset in datasets]
    fig = build_figure(exp, collect_cells(exp, tmp_path))
    assert fig.data[0].y == (None,) * 3
    assert fig.data[-1].text == ("1.1 s",) * 3
