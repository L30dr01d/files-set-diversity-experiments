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
            for k in ([None] if m in ("random", "tsdm") else [10])
        ]
        tasks.append(dict(task=task, rows=rows, failed=list(range(n))))
    data = summarize(tasks, 10)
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
        ids=list(range(100)),
        settings=storage.settings(2025),
        failed=[],
        counts={},
        digest="1" * 64,
        vector_hash="2" * 64,
    )
    (tmp_path / "x.json").write_text(json.dumps(dict(data, rows=[])))
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"x":{}}')
    with pytest.raises(ValueError):
        report.read_tasks(tmp_path, ["x"])
    manifest.write_text(json.dumps(dict(x=data)))
    with pytest.raises(ValueError):
        report.read_tasks(tmp_path, ["x"], 2026)
