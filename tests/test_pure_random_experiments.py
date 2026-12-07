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
            assert len(fig.data) == 6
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
