import json

import pytest
import panhard_filter
import panhard_optimized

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
    def panhard(paths, ranking, *, filter_fn=panhard_filter.filter_paths):
        assert filter_fn is panhard_filter.filter_paths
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
    panhard = timing.run_timing(EXP, "suite", tmp_path, tmp_path, "panhard", clock=clock)
    assert events == ["clock", "rni", "clock"]
    fast = timing.run_timing(EXP, "suite", tmp_path, tmp_path, "fast", clock=clock)
    data = {**panhard, **fast}
    from experiment_runner.results import validate_payload
    validate_payload(EXP, "panhard", panhard)
    validate_payload(EXP, "fast", fast)
    if failure:
        assert data == dict(panhard_seconds=3, preparation_seconds=None, filter_seconds=None)
        return
    assert events == ["clock", "rni", "clock", "build", "clock", "verilator", "clock", "select", "clock"]
    assert data == dict(panhard_seconds=3, preparation_seconds=5, filter_seconds=2)


def test_grouped_timing_bars():
    data = dict(panhard_seconds=3, preparation_seconds=5, filter_seconds=2)
    fig = build_figure(EXP, {
        ("missing", "fast"): None,
        ("suite", "fast"): data,
        ("suite", "panhard"): data,
        ("suite", "panhard-optimized"): dict(panhard_seconds=2),
    })
    optimized, preparation, selection, panhard = fig.data
    assert optimized.name == "panhard-optimized-rni"
    assert panhard.name == "panhard-rni"
    assert [t.offsetgroup for t in fig.data] == ["panhard-optimized", "fast", "fast", "panhard"]
    assert panhard.x == ("suite", "missing")
    assert [t.y for t in fig.data] == [(2, None), (5, None), (2, None), (3, None)]
    assert preparation.offsetgroup == selection.offsetgroup != panhard.offsetgroup
    assert selection.text[0] == "7 s"
    assert panhard.marker.color == "#636efa"
    assert selection.marker.color == "#00cc96"


def test_configured_worker_and_checkpoint(tmp_path, monkeypatch):
    from pathlib import Path

    from experiment_runner.config import load_config
    from experiment_runner.measurements import TIMING_COLUMNS, measurements
    from experiment_runner.results import collect_cells
    from experiment_runner.worker import run_worker

    root = Path(__file__).resolve().parents[1]
    exp = next(e for e in load_config(root) if e.type == KIND)
    datasets = ("001_random_sv_50", "018_duplicates_001_sv_100", "009_random_sv_150")
    assert exp.datasets == datasets
    calls = []

    def measure(experiment, dataset, root, scratch, tool):
        calls.append((dataset, tool))
        if tool == "fast":
            return dict(preparation_seconds=1, filter_seconds=0.1)
        return dict(panhard_seconds=2 if tool == "panhard-optimized" else None)

    monkeypatch.setattr("experiment_runner.timing_panhard_vs_fast_adequate.run_timing", measure)
    for job in reversed(measurements(exp)):
        run_worker(exp, job, root, tmp_path)
    assert calls == list(reversed([(d, t) for d in datasets for t in TIMING_COLUMNS]))
    fig = build_figure(exp, collect_cells(exp, tmp_path))
    assert fig.data[0].y == (2,) * 3
    assert fig.data[-1].y == (None,) * 3
    assert fig.data[2].text == ("1.1 s",) * 3


def test_fast_job_with_one_file_previews_only_fast(tmp_path, monkeypatch):
    from experiment_runner import timing_panhard_vs_fast_adequate as timing

    directory = tmp_path / "datasets" / "suite"
    directory.mkdir(parents=True)
    (directory / "a.sv").touch()
    monkeypatch.setattr(timing, "_time_fast", lambda *args: (5, 2))
    data = timing.run_timing(EXP, "suite", tmp_path, tmp_path, "fast")
    figure = build_figure(EXP, {("suite", "fast"): data})
    assert figure.layout.title.text == "Timing"
    assert [trace.y for trace in figure.data] == [(5,), (2,)]


def test_historical_timing_checkpoint(tmp_path):
    from experiment_runner.results import collect_cells

    path = tmp_path / EXP.id / "0-0.json"
    path.parent.mkdir()
    data = dict(panhard_seconds=2, preparation_seconds=3, filter_seconds=1)
    path.write_text(json.dumps(dict(experiment=EXP.id, cluster=0, dataset="suite",
                                    column="coverage", payload=data)))
    fig = build_figure(EXP, collect_cells(EXP, tmp_path))
    assert fig.data[0].y == (None, None)
    assert fig.data[-1].y == (2, None)
    assert [trace.y for trace in fig.data[1:3]] == [(3, None), (1, None)]


def test_numbered_timing_checkpoints(tmp_path):
    from experiment_runner.results import collect_cells

    directory = tmp_path / EXP.id
    directory.mkdir()
    for suffix, tool, payload in [
        ("3", "panhard", dict(panhard_seconds=4)),
        ("4", "fast", dict(preparation_seconds=3, filter_seconds=1)),
        ("optimized.1", "panhard-optimized", dict(panhard_seconds=8)),
    ]:
        record = dict(experiment=EXP.id, dataset="missing", column=tool, payload=payload,
                      measurement=f"{EXP.id}.{suffix}")
        (directory / f"{suffix}.json").write_text(json.dumps(record))
    fig = build_figure(EXP, collect_cells(EXP, tmp_path))
    assert [trace.y for trace in fig.data] == [(None, 8), (None, 3), (None, 1), (None, 4)]
    assert fig.layout.title.text == "Timing (3 missing)"
    assert max(fig.layout.yaxis.tickvals) == 8


@pytest.mark.parametrize("tool", ["panhard-optimized", "panhard"])
def test_validate_panhard_timing(tool):
    from experiment_runner.results import validate_payload

    validate_payload(EXP, tool, dict(panhard_seconds=None))
    with pytest.raises(ValueError, match="invalid panhard_seconds"):
        validate_payload(EXP, tool, dict(panhard_seconds=-1))


def test_optimized_timing_preview(tmp_path, monkeypatch):
    from experiment_runner import timing_panhard_vs_fast_adequate as timing

    directory = tmp_path / "datasets" / "suite"
    directory.mkdir(parents=True)
    paths = [directory / name for name in ("a.sv", "b.sv")]
    for path in paths:
        path.touch()
    events = []
    def timed_filter(files, ranking, *, filter_fn):
        events.append((files, ranking, filter_fn))
        return object()
    monkeypatch.setattr(timing, "timed_panhard_filter", timed_filter)
    ticks = iter([2, 10])
    def clock():
        events.append("clock")
        return next(ticks)
    data = timing.run_timing(EXP, "suite", tmp_path, tmp_path, "panhard-optimized", clock=clock)
    assert events == ["clock", (paths, "rni", panhard_optimized.filter_paths), "clock"]
    trace, = build_figure(EXP, {("suite", "panhard-optimized"): data}).data
    assert trace.y == (8,)
