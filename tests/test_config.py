import json
from pathlib import Path

import pytest

from experiment_runner.config import (
    KNOWN_TYPES,
    ConfigError,
    Experiment,
    load_config,
    load_experiments,
    validate_paths,
)


def _write(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_known_experiment_types():
    assert KNOWN_TYPES == frozenset(
        {
            "mutations",
            "t5_classification",
            "bbh_failure_discovery",
            "score_per_measure",
            "measure_per_set",
            "score_for_fastr",
            "score_for_random_filter",
            "score_for_pure_random",
            "coverage_with_filter_pure_random",
            "issues_after_filter_pure_random",
            "score_for_panhard",
            "timing_panhard_vs_fast_adequate",
            "issues_after_filter_fast",
            "issues_after_filter_panhard",
            "coverage_with_filter_fast",
            "coverage_with_filter_panhard",
        }
    )


def test_coverage_with_filter_experiment_is_configured():
    repo = Path(__file__).resolve().parents[1]
    loaded = load_experiments(repo / "experiments.json")
    matches = [exp for exp in loaded if exp.id == "22_coverage_wih_filter_random_sv"]
    assert len(matches) == 1
    assert matches[0].type == "coverage_with_filter_fast"
    assert matches[0].datasets == ("001_random_sv_50",)
    assert matches[0].tools == ()


def test_load_experiments_reads_fields(tmp_path: Path):
    _write(
        tmp_path / "experiments.json",
        {
            "experiments": [
                {
                    "id": "ex1",
                    "type": "score_per_measure",
                    "title": "Hello viewers",
                    "datasets": ["016_algos_java_1_task_10_variants_10"],
                    "tools": ["levassor-measure"],
                }
            ]
        },
    )
    loaded = load_experiments(tmp_path / "experiments.json")
    assert loaded == [
        Experiment(
            id="ex1",
            type="score_per_measure",
            title="Hello viewers",
            datasets=("016_algos_java_1_task_10_variants_10",),
            tools=("levassor-measure",),
        )
    ]


def test_duplicate_id_raises(tmp_path: Path):
    entry = {
        "id": "ex1",
        "type": "score_per_measure",
        "title": "t",
        "datasets": ["a"],
        "tools": ["b"],
    }
    _write(tmp_path / "experiments.json", {"experiments": [entry, dict(entry)]})
    with pytest.raises(ConfigError, match="duplicate"):
        load_experiments(tmp_path / "experiments.json")


def test_missing_title_raises(tmp_path: Path):
    _write(
        tmp_path / "experiments.json",
        {
            "experiments": [
                {
                    "id": "ex1",
                    "type": "score_per_measure",
                    "datasets": ["a"],
                    "tools": ["b"],
                }
            ]
        },
    )
    with pytest.raises(ConfigError, match="title"):
        load_experiments(tmp_path / "experiments.json")


def test_empty_datasets_raises(tmp_path: Path):
    _write(
        tmp_path / "experiments.json",
        {
            "experiments": [
                {
                    "id": "ex1",
                    "type": "score_per_measure",
                    "title": "t",
                    "datasets": [],
                    "tools": ["b"],
                }
            ]
        },
    )
    with pytest.raises(ConfigError, match="datasets"):
        load_experiments(tmp_path / "experiments.json")


def test_load_experiments_accepts_new_types(tmp_path: Path):
    _write(
        tmp_path / "experiments.json",
        {
            "experiments": [
                {
                    "id": "bars",
                    "type": "measure_per_set",
                    "title": "Bars",
                    "datasets": ["ds-a"],
                    "tools": ["levassor-measure"],
                },
                {
                    "id": "fastr",
                    "type": "score_for_fastr",
                    "title": "Fastr",
                    "datasets": ["ds-a"],
                    "tools": ["levassor-measure"],
                },
                {
                    "id": "rand",
                    "type": "score_for_random_filter",
                    "title": "Random filter",
                    "datasets": ["ds-a"],
                    "tools": ["levassor-measure"],
                },
                {
                    "id": "panhard",
                    "type": "score_for_panhard",
                    "options": {"ranking": "dpi"},
                    "title": "Panhard filter",
                    "datasets": ["ds-a"],
                    "tools": ["panhard-measure"],
                },
            ]
        },
    )
    loaded = load_experiments(tmp_path / "experiments.json")
    assert [exp.type for exp in loaded] == [
        "measure_per_set",
        "score_for_fastr",
        "score_for_random_filter",
        "score_for_panhard",
    ]


def test_unknown_type_raises(tmp_path: Path):
    _write(
        tmp_path / "experiments.json",
        {
            "experiments": [
                {
                    "id": "ex1",
                    "type": "budget_curve",
                    "title": "t",
                    "datasets": ["a"],
                    "tools": ["b"],
                }
            ]
        },
    )
    with pytest.raises(ConfigError, match="budget_curve"):
        load_experiments(tmp_path / "experiments.json")


def test_invalid_json_raises(tmp_path: Path):
    (tmp_path / "experiments.json").write_text("{", encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid"):
        load_experiments(tmp_path / "experiments.json")


def test_missing_file_raises(tmp_path: Path):
    with pytest.raises(ConfigError, match="experiments.json"):
        load_experiments(tmp_path / "experiments.json")


def test_validate_paths_requires_directories(tmp_path: Path):
    exp = Experiment(
        id="ex1",
        type="score_per_measure",
        title="t",
        datasets=("missing-ds",),
        tools=("missing-tool",),
    )
    with pytest.raises(ConfigError, match="missing-ds"):
        validate_paths(tmp_path, [exp])


def test_load_config_accepts_existing_dirs(tmp_path: Path):
    (tmp_path / "datasets" / "ds-a").mkdir(parents=True)
    (tmp_path / "tools" / "tool-a").mkdir(parents=True)
    _write(
        tmp_path / "experiments.json",
        {
            "experiments": [
                {
                    "id": "ex1",
                    "type": "score_per_measure",
                    "title": "t",
                    "datasets": ["ds-a"],
                    "tools": ["tool-a"],
                }
            ]
        },
    )
    loaded = load_config(tmp_path)
    assert loaded[0].id == "ex1"


@pytest.mark.parametrize("tools", [[], None, [" "]])
def test_explicit_empty_tools_are_valid(tmp_path, tools):
    record = {
        "id": "coverage",
        "type": "coverage_with_filter_fast",
        "title": "Coverage",
        "datasets": ["dataset"],
        "tools": tools,
    }
    path = _write(tmp_path / "experiments.json", {"experiments": [record]})
    if tools == []:
        assert load_experiments(path)[0].tools == ()
        record["datasets"] = []
        _write(path, {"experiments": [record]})
        with pytest.raises(ConfigError, match="datasets"):
            load_experiments(path)
    else:
        with pytest.raises(ConfigError, match="tools"):
            load_experiments(path)


@pytest.mark.parametrize("options", [{}, {"ranking": "unknown"}, {"ranking": None}, []])
def test_panhard_requires_ranking(tmp_path, options):
    entry = dict(id="ranked", type="coverage_with_filter_panhard", title="Coverage",
                 datasets=["suite"], tools=[], options=options)
    with pytest.raises(ConfigError, match="options"):
        load_experiments(_write(tmp_path / "experiments.json", {"experiments": [entry]}))
