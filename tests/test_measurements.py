from dataclasses import replace
from pathlib import Path

import pytest

from experiment_runner.cli import matrix_payload
from experiment_runner.config import ConfigError, DEDICATED_TYPES, load_config


def test_batched_catalog():
    experiments = load_config(Path(__file__).resolve().parents[1])
    groups = [[], [], []]
    for exp in experiments:
        prefix = int(exp.id[:2])
        groups[(prefix > 4) + (prefix > 17)].append(exp.id)
    assert [len(matrix_payload(experiments, ids)["include"]) for ids in groups] == [65, 49, 198]
    assert [exp.id[:2] for exp in experiments if exp.parallelize] == ["03", "16", "21", "21", "25", "31"]
    rows = matrix_payload(experiments, groups[2])["include"]
    assert len({row["id"] for row in rows}) == 198
    assert sum(row["id"].startswith("21_") for row in rows) == 80
    assert sum(row["id"].startswith("20_") for row in rows) == 50
    from experiment_runner.measurements import ci_measurements, measurement_id
    for ids in groups:
        expected = sorted((e.id, measurement_id(e, m)) for e in experiments
                          if e.id in ids and not e.disable_reason and e.type not in DEDICATED_TYPES
                          for m in ci_measurements(e))
        actual = sorted((row["experiment_id"], key) for row in matrix_payload(experiments, ids)["include"]
                        for key in row["slots"])
        assert actual == expected
    assert matrix_payload(experiments, ["16_deptycheck"]) == {"include": []}
    assert matrix_payload(experiments, []) == {"include": []}
    for invalid in [["unknown"], groups[0] * 2]:
        with pytest.raises(ConfigError):
            matrix_payload(experiments, invalid)


def test_levassor_v4_experiments():
    from experiment_runner.paths import load_score
    from experiment_runner.plotting import RESIDUAL_COLOR, tool_color

    assert callable(load_score("levassor-measure"))
    assert callable(load_score("levassor-v4"))
    experiments = load_config(Path(__file__).resolve().parents[1])
    assert all("levassor-v3" not in exp.tools for exp in experiments)
    assert len([e for e in experiments if "levassor-v4" in e.tools]) == 7
    selected = [exp for exp in experiments if "levassor-v4" in exp.tools]
    assert {exp.id for exp in selected} == {
        "01_different_sv_sets",
        "07_dataset_time",
        "11_one_file",
        "17_similar_random_different_vs_duplicates",
        "21_samle_sv_panhard_filter_dpi",
        "21_samle_sv_panhard_filter_rni",
        "31_score_for_pure_random",
    }
    assert all("levassor-measure" in exp.tools for exp in selected)
    datasets = {exp.id[:2]: exp.datasets for exp in selected}
    assert [name[:3] for name in datasets["01"]] == [
        "001", "002", "003", "004", "005", "008", "017", "020", "021",
    ]
    assert "075_pure_random_100" in datasets["31"]
    for exp in selected:
        colors = {tool: tool_color(tool, i) for i, tool in enumerate(exp.tools)}
        assert colors.pop("levassor-v4") == "#e377c2"
        assert "#e377c2" not in {*colors.values(), RESIDUAL_COLOR}


@pytest.mark.parametrize("kind", ["score_for_fastr", "score_for_random_filter"])
def test_filtered_dataset_runs_once_with_all_scorers(kind, tmp_path, monkeypatch):
    from experiment_runner import worker
    from experiment_runner.config import Experiment, FASTR_ALGORITHMS
    from experiment_runner.measurements import measurements

    exp = Experiment("filtered", kind, "Filtered", ("a", "b"), ("x", "y"), options={"ranking": "dpi"})
    calls = []

    def calculate(subset, root, **options):
        calls.append((subset.datasets, subset.tools))
        return {"a": dict.fromkeys(FASTR_ALGORITHMS, {}) if kind == "score_for_fastr" else {}}

    monkeypatch.setattr(worker, "run_" + kind, calculate)
    jobs = measurements(exp)
    assert len(jobs) == 2
    worker.run_worker(exp, jobs[0], tmp_path, tmp_path)
    assert calls == [(("a",), ("x", "y"))]
    assert len(list(tmp_path.rglob("*.json"))) == 2


def test_worker_resolves_in_selected_experiment_when_global_matrix_overflows(tmp_path, monkeypatch):
    from experiment_runner import cli, worker
    from experiment_runner.config import Experiment

    large = Experiment("alpha", "measure_per_set", "Large", tuple(map(str, range(513))), ("m",), parallelize=True)
    other = Experiment("alpha--1", "coverage_with_filter_fast", "Coverage", ("d",), ())
    with pytest.raises(ValueError, match="256"):
        matrix_payload([large, other], ["alpha"])
    assert matrix_payload([large, other], [other.id])["include"][0]["experiment_id"] == other.id
    monkeypatch.setattr(cli, "load_config", lambda root: [large, other])
    calls = []

    def calculate(exp, dataset, columns, root, scratch):
        calls.append(exp.id)
        return dict.fromkeys(columns)

    monkeypatch.setattr(worker, "compute_measurement", calculate)
    assert cli.main(["worker", other.id, "--results-dir", str(tmp_path)]) == 0
    assert calls == [other.id]


def test_timing_matrix_identifies_workers_that_need_analyzers():
    from experiment_runner.config import Experiment, TIMING_TYPE

    exp = Experiment("time", TIMING_TYPE, "Timing", ("a", "b"), ())
    rows = matrix_payload([exp])["include"]
    assert len(rows) == 3
    assert rows == matrix_payload([replace(exp, parallelize=True)])["include"]
    for row in rows:
        assert row["needs_analyzers"] == any("tools=fast" in key.split(".") for key in row["slots"])


def test_grouped_worker(tmp_path, monkeypatch):
    from experiment_runner import cli, worker
    from experiment_runner.config import Experiment
    from experiment_runner.measurements import measurements

    exp = Experiment("demo", "score_per_measure", "Demo", ("suite-a", "suite-b"), ("first-measure", "second-measure"))
    monkeypatch.setattr(cli, "load_config", lambda root: [exp])
    monkeypatch.setattr(worker, "compute_measurement", lambda exp, ds, cols, *args: dict.fromkeys(cols))
    calls = []

    def record(exp, job, root, directory):
        calls.append(job.id)
        worker.run_worker(exp, job, root, directory)

    monkeypatch.setattr(cli, "run_worker", record)
    assert cli.main(["worker", exp.id, "--results-dir", str(tmp_path)]) == 0
    assert calls == [m.id for m in measurements(exp)]
    assert len(list(tmp_path.rglob("*.json"))) == 4
    preview, = tmp_path.glob("*.html")
    assert preview.name == "demo.html"
    html = preview.read_text()
    assert all(name in html for name in exp.datasets + exp.tools)
