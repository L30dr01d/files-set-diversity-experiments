from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

TIMING_TYPE = "timing_panhard_vs_fast_adequate"
T5_TYPE = "t5_classification"
BBH_TYPE = "bbh_failure_discovery"
DEDICATED_TYPES = frozenset({"mutations", T5_TYPE, BBH_TYPE})
PANHARD_TYPES = frozenset({
    TIMING_TYPE, "score_for_panhard", "issues_after_filter_panhard", "coverage_with_filter_panhard",
})

REPEATED_SCORE_TYPES = frozenset({"score_for_pure_random", "score_for_panhard"})
REPEATED_RANDOM_TYPES = REPEATED_SCORE_TYPES | {"issues_after_filter_pure_random"}

PURE_RANDOM_TYPES = frozenset({
    "score_for_pure_random", "coverage_with_filter_pure_random", "issues_after_filter_pure_random",
})

KNOWN_TYPES = frozenset(
    {
        *PANHARD_TYPES,
        *PURE_RANDOM_TYPES,
        *DEDICATED_TYPES,
        "score_per_measure",
        "measure_per_set",
        "score_for_fastr",
        "score_for_random_filter",
        "issues_after_filter_fast",
        "coverage_with_filter_fast",
    }
)


class ConfigError(ValueError):
    pass


FASTR_ALGORITHMS = ("FAST++", "FAST-CS")


@dataclass(frozen=True)
class Experiment:
    id: str
    type: str
    title: str
    datasets: tuple[str, ...]
    tools: tuple[str, ...]
    disable_reason: str | None = None
    options: dict = field(default_factory=dict)
    parallelize: bool = False


def random_seeds(experiment: Experiment) -> range:
    start = experiment.options.get("seed", 0)
    return range(start, start + 10)


def _require_nonempty_str(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"missing {field}")
    return value


def _require_name_tuple(
    value: object, field: str, *, allow_empty: bool = False
) -> tuple[str, ...]:
    if not isinstance(value, list) or (not value and not allow_empty):
        raise ConfigError(f"missing {field}")
    names: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"missing {field}")
        names.append(item)
    return tuple(names)


def load_experiments(path: Path) -> list[Experiment]:
    if not path.is_file():
        raise ConfigError(f"missing experiments.json: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid experiments.json: {exc}") from exc
    return parse_config(payload)


def parse_config(payload: dict) -> list[Experiment]:
    if not isinstance(payload, dict) or not isinstance(payload.get("experiments"), list):
        raise ConfigError("missing experiments")
    experiments: list[Experiment] = []
    seen: set[str] = set()
    for raw in payload["experiments"]:
        if not isinstance(raw, dict):
            raise ConfigError("invalid experiment")
        exp_id = _require_nonempty_str(raw.get("id"), "id")
        if exp_id in seen:
            raise ConfigError(f"duplicate id: {exp_id}")
        seen.add(exp_id)
        exp_type = _require_nonempty_str(raw.get("type"), "type")
        if exp_type == "coverage_with_filter":
            exp_type = "coverage_with_filter_fast"
        if exp_type not in KNOWN_TYPES:
            raise ConfigError(f"unknown type: {exp_type}")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", exp_id):
            raise ConfigError(f"invalid experiment id: {exp_id}")
        parallelize = raw.get("parallelize", False)
        if not isinstance(parallelize, bool):
            raise ConfigError(f"{exp_id}: parallelize must be a boolean")
        options = raw.get("options", {})
        if not isinstance(options, dict):
            raise ConfigError("options must be an object")
        if exp_type in PANHARD_TYPES and options.get("ranking") not in ("dpi", "rni"):
            raise ConfigError(f"{exp_type} requires options.ranking of dpi or rni")
        if exp_type == "mutations":
            options = {"seed": 0, **options}
        if (exp_type in PURE_RANDOM_TYPES or exp_type in ("mutations", "score_for_panhard")) and type(options.get("seed", 0)) is not int:
            raise ConfigError(f"{exp_type} requires an integer seed")
        if exp_type == "mutations" and not 0 <= options["seed"] < 2**32:
            raise ConfigError("mutations requires a seed between 0 and 4294967295")
        datasets = _require_name_tuple(raw.get("datasets"), "datasets")
        tools = _require_name_tuple(raw.get("tools"), "tools", allow_empty=True)
        if len(set(datasets)) != len(datasets) or len(set(tools)) != len(tools):
            raise ConfigError(f"{exp_id}: duplicate dataset or tool")
        if exp_type in ("score_per_measure", "measure_per_set", "score_for_fastr", "score_for_random_filter", "score_for_pure_random") and not tools:
            raise ConfigError(f"{exp_id}: missing tools")
        if exp_type == TIMING_TYPE and tools:
            raise ConfigError(f"{exp_type} takes datasets and no tools")
        if exp_type == BBH_TYPE and (datasets != ("bbh",) or tools or type(options.get("seed")) is not int):
            raise ConfigError("bbh_failure_discovery requires dataset bbh, no tools and an integer seed")
        if exp_type == T5_TYPE and (datasets != ("t5",) or tools):
            raise ConfigError(f"{exp_type} requires dataset t5 and no tools")
        if (exp_type == "mutations" or exp_type.startswith("issues_after_filter_")) and (len(datasets) != 1 or tools):
            raise ConfigError(f"{exp_type} takes exactly one dataset and no tools")
        experiments.append(
            Experiment(
                id=exp_id,
                type=exp_type,
                options=options.copy(),
                parallelize=parallelize,
                title=_require_nonempty_str(raw.get("title"), "title"),
                datasets=datasets,
                tools=tools,
                disable_reason=(
                    _require_nonempty_str(raw["disable_reason"], "disable_reason")
                    if "disable_reason" in raw else None
                ),
            )
        )
    return experiments


def validate_paths(root: Path, experiments: Sequence[Experiment]) -> None:
    for exp in experiments:
        for name in exp.datasets:
            if Path(name).name != name or name in (".", ".."):
                raise ConfigError(f"invalid dataset: {name}")
            path = root / "datasets" / name
            if exp.type not in (T5_TYPE, BBH_TYPE) and not path.is_dir():
                raise ConfigError(f"dataset directory missing: {name}")
            if exp.type == "mutations" and sum(p.is_file() for p in path.glob("*.sv")) < 2:
                raise ConfigError(f"{name}: mutations requires at least two .sv files")
        for name in exp.tools:
            if Path(name).name != name or name in (".", ".."):
                raise ConfigError(f"invalid tool: {name}")
            path = root / "tools" / name
            if not path.is_dir():
                raise ConfigError(f"tool directory missing: {name}")


def load_config(root: Path) -> list[Experiment]:
    experiments = load_experiments(root / "experiments.json")
    validate_paths(root, experiments)
    return experiments
