import pytest

from experiment_runner.bbh.plots import COLORS
from experiment_runner.bbh.report import render, summarize


def test_report(tmp_path):
    tasks = []
    for task, n in [("navigate", 1), ("empty", 0)]:
        rows = [
            dict(
                method=m,
                references=r,
                candidate_size=k,
                counts=[0] + [n] * 100,
                apfd=99.5 if n else None,
                repetition=0,
            )
            for m in ("random", "tsdm", "ncd", "word_2gram", "char_2gram", "sbert")
            for r in ("full", "selective")
            for k in ([None] if m in ("random", "tsdm") else ["all"])
        ]
        tasks.append(dict(task=task, rows=rows, failed=list(range(n))))
    data = summarize(tasks)
    assert sorted(data["boxes"]) == list(range(5, 51, 5))
    assert len(data["violins"]) == 4 and data["violins"]["ncd"]["full"] == [99.5]
    assert data["curves"]["navigate"]["random"]["mean"][-1] == 100
    assert data["boxes"][5]["random"] == [100]
    assert data["table"]["empty"]["tsdm"] is None
    assert list(COLORS.values()) == ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd"]
    with pytest.raises(ValueError):
        render(tmp_path, tmp_path)


def test_violin_bounds():
    pytest.importorskip("seaborn")
    from matplotlib.figure import Figure

    from experiment_runner.bbh.plots import violins

    ax = Figure().subplots()
    violins(ax, {"ncd": {"full": [2, 50, 55], "selective": [2, 50, 56]}})
    assert ax.get_xlim()[0] >= 0 and ax.get_xlim()[1] <= 100


def test_incomplete_manifest(tmp_path, monkeypatch):
    import json
    from experiment_runner.bbh import report, storage

    monkeypatch.setattr(report, "validate", lambda _: None)
    data = dict(
        task="x",
        ids=[f"{i:04}" for i in range(146)],
        settings=storage.settings(2025),
        failed=[],
        counts={"original": {"inputs": 146, "failures": 0}},
        digest="1" * 64,
        vector_hash="2" * 64,
    )
    (tmp_path / "x.json").write_text(json.dumps(dict(data, rows=[])))
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"x":{}}')
    with pytest.raises(ValueError):
        report.read_tasks(tmp_path, ["x"])
    manifest.write_text(json.dumps(dict(x=data)))
    assert report.read_tasks(tmp_path, ["x"], 2025)
    with pytest.raises(ValueError):
        report.read_tasks(tmp_path, ["x"], 2026)
    data["ids"] = data["ids"][:100]
    manifest.write_text(json.dumps(dict(x=data)))
    (tmp_path / "x.json").write_text(json.dumps(dict(data, rows=[])))
    with pytest.raises(ValueError):
        report.read_tasks(tmp_path, ["x"], 2025)


def test_caption_free_images(tmp_path, monkeypatch):
    from matplotlib import pyplot as plt
    from experiment_runner.bbh import plots

    monkeypatch.setattr(plots, "violins", lambda ax, values: None)
    images = []

    def check(fig, path):
        assert not fig.texts
        assert all("TABLE I" not in ax.get_title() for ax in fig.axes)
        images.append(path.name)
        plt.close(fig)

    monkeypatch.setattr(plots, "save", check)
    tasks = {"dyck_languages": {}, "navigate": {}}
    data = dict(table={}, boxes={5: {}}, curves=tasks, violins={})
    monkeypatch.setattr(plots, "boxes", lambda ax, values: None)
    plots.draw(data, {}, dict.fromkeys(tasks, (0, 250)), tmp_path)
    assert images == ["table-1", "fig-2", "fig-3", "fig-4", *tasks]


def test_percentages_use_each_task_size():
    from matplotlib.figure import Figure
    from experiment_runner.bbh.plots import curve

    tasks = []
    for size in (146, 250):
        rows = [
            dict(method=m, references="full", counts=list(range(size + 1)), apfd=50)
            for m in COLORS
        ]
        tasks.append(dict(task=str(size), failed=list(range(size)), rows=rows))
    data = summarize(tasks)
    assert data["boxes"][5]["random"] == pytest.approx([50 * (7 / 146 + 12 / 250)])
    assert data["boxes"][50]["random"] == [50]
    ax = Figure().subplots()
    curve(ax, "example", data["curves"]["250"], 250, 250)
    assert "tests=250" in ax.get_title()
    assert ax.lines[0].get_xdata()[125] == 50
    assert ax.lines[0].get_xdata()[-1] == 100
