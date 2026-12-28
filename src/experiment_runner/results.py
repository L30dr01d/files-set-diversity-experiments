"""Per-cell checkpoints. Artifact downloads may introduce an enclosing directory."""

import json
import math
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from .config import Experiment, REPEATED_RANDOM_TYPES, REPEATED_SCORE_TYPES, TIMING_TYPE, random_seeds
from .measurements import RETIRED_MEASURE, Measurement, checkpoint_columns, ci_measurements, measurements


def subset_digest(paths):
    names = sorted(p.name for p in paths)
    return sha256(json.dumps(names, ensure_ascii=True).encode()).hexdigest()


def cell_path(directory: Path, experiment: Experiment, job: Measurement, dataset: str, column: str) -> Path:
    columns = job.columns
    if experiment.type in ("score_for_panhard", "score_for_pure_random"):
        columns = checkpoint_columns(columns)
    position = job.datasets.index(dataset) * len(columns) + columns.index(column)
    return directory / experiment.id / f"{job.id}.{position}.json"


def write_cell(
    directory: Path,
    experiment: Experiment,
    job: Measurement,
    dataset: str,
    column: str,
    payload: dict | None,
) -> None:
    target = cell_path(directory, experiment, job, dataset, column)
    target.parent.mkdir(parents=True, exist_ok=True)
    record = dict(
        experiment=experiment.id,
        measurement=job.id,
        dataset=dataset,
        column=column,
        payload=payload,
    )
    with NamedTemporaryFile("w", dir=target.parent, delete=False, suffix=".tmp") as f:
        json.dump(record, f, allow_nan=False)
    Path(f.name).replace(target)


def seed_runs(data):
    if not data:
        return []
    return data["runs"] if "runs" in data else [data]


def for_seed(data, seed):
    if data is None or seed is None:
        return data
    return {"runs": [run for run in seed_runs(data) if run["seed"] == seed]}


def _without_resource_readings(run):
    steps = []
    for step in run["steps"]:
        if "measures" in step:
            measures = {name: {k: v for k, v in reading.items() if k not in ("seconds", "peak_memory_mib")}
                        for name, reading in step["measures"].items()}
            step = {**step, "measures": measures}
        steps.append(step)
    result = {**run, "steps": steps}
    result.pop("filter_seconds", None)
    return result


def merge_runs(*payloads):
    by_seed = {}
    initial = None
    for data in payloads:
        for run in seed_runs(data):
            first = run["steps"][0]
            identity = first["remaining_count"], first.get("subset_digest")
            if initial is not None and identity != initial:
                raise ValueError("random runs have a different initial set")
            initial = identity
            seed = run["seed"]
            previous = by_seed.setdefault(seed, run)
            if previous != run and _without_resource_readings(previous) != _without_resource_readings(run):
                raise ValueError(f"conflicting result for seed {seed}")
    return {"runs": [by_seed[seed] for seed in sorted(by_seed)]}


def _validate_mutations(experiment, data):
    from fast_filter import budget_from_percent
    from .mutation_filters import SEEDS
    from .mutation_pipeline import LABELS, OUTCOMES, SAMPLE_SIZE

    if not isinstance(data, dict) or data.get("labels") != list(LABELS):
        raise ValueError("invalid mutation categories")
    files, detected, sampled = (data.get(key) for key in ("files", "detected", "sampled"))
    lengths = [1] + [len(SEEDS)] * (len(LABELS) - 1)
    for counts in (files, detected):
        if (not isinstance(counts, list) or len(counts) != len(LABELS)
                or any(not isinstance(group, list) or len(group) != length
                       for group, length in zip(counts, lengths, strict=True))
                or any(type(n) is not int or n < 0 or n > counts[0][0]
                       for group in counts for n in group)):
            raise ValueError("invalid mutation counts or subset exceeds Original")
    original = files[0][0]
    if (any(min(group) < 2 for group in files[:4])
            or set(files[4]) != {budget_from_percent(original, 50)} or not min(files[5])
            or (experiment.datasets == ("009_random_sv_150",) and original != 150)):
        raise ValueError("invalid mutation set sizes")
    if (detected[0][0] > SAMPLE_SIZE or not isinstance(sampled, list) or len(sampled) != SAMPLE_SIZE
            or not all(isinstance(item, str) and item.strip() for item in sampled)
            or len(set(sampled)) != SAMPLE_SIZE):
        raise ValueError("expected 100 distinct mutations")
    # Older result cells contain only the box plot summaries.
    if "designs" in data or "outcomes" in data:
        designs, outcomes = data.get("designs"), data.get("outcomes")
        if (not isinstance(designs, list) or len(designs) != original
                or not all(isinstance(name, str) and name.strip() for name in designs)
                or len(set(designs)) != original
                or not isinstance(outcomes, list) or len(outcomes) != SAMPLE_SIZE
                or any(not isinstance(row, list) or len(row) != original
                       or any(value not in OUTCOMES for value in row) for row in outcomes)
                or sum(any(value != "Unchanged" for value in row) for row in outcomes)
                != detected[0][0]):
            raise ValueError("invalid mutation heatmap")


def validate_payload(experiment, column, data):
    if experiment.type == "mutations":
        _validate_mutations(experiment, data)
        return
    if data is None:
        return

    if experiment.type in REPEATED_RANDOM_TYPES:
        if "runs" in data:
            seeds = [run["seed"] for run in data["runs"]]
            if len(set(seeds)) != len(seeds):
                raise ValueError("duplicate random seed")
            for run in data["runs"]:
                validate_payload(experiment, column, run)
            merge_runs(data)
            return
        if type(data["seed"]) is not int or data["seed"] not in random_seeds(experiment):
            raise ValueError("unexpected random seed")
        counts = [step["remaining_count"] for step in data["steps"]]
        if not counts or counts != list(range(counts[0], 1, -1)):
            raise ValueError("incomplete one-file removal sequence")

    def score(measure):
        value = measure["value"]
        if value is not None and (
            type(value) not in (int, float) or not math.isfinite(value)
        ):
            raise ValueError("invalid score value")

    kind = experiment.type
    if kind in ("score_per_measure", "measure_per_set"):
        score(data)
    elif kind == "score_for_fastr":
        from .score_for_fastr import BUDGET_PCTS

        for budget in BUDGET_PCTS:
            for scorer in experiment.tools:
                score(data[str(budget)]["measures"][scorer])
    elif kind == TIMING_TYPE:
        if column == "fast":
            fields = ("preparation_seconds", "filter_seconds")
            if (data["preparation_seconds"] is None) != (data["filter_seconds"] is None):
                raise ValueError("incomplete FAST timing")
        elif column in ("panhard", "panhard-optimized"):
            fields = ("panhard_seconds",)
        else:
            raise ValueError(f"unknown timing tool: {column}")
        for field in fields:
            value = data[field]
            if value is None:
                continue
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"invalid {field}")
    elif kind == "issues_after_filter_fast":
        from .coverage_with_filter_fast import FILTER_DRAWS
        from .issues_after_filter_fast import ANALYZERS, METRICS, SETS

        for tool, _, _ in ANALYZERS:
            if len(data[tool]) != FILTER_DRAWS:
                raise ValueError("invalid issue draw count")
            for draw in data[tool]:
                # Historical FAST checkpoints only recorded the 50% budget.
                categories = SETS if {"25%", "75%"} & draw.keys() else ("Original", "50%", "Line adequate", "MC/DC adequate")
                for category in categories:
                    row = draw[category]
                    if any(type(row[k]) is not int or row[k] < 0 for k, _ in METRICS):
                        raise ValueError("invalid issue count")
                    if row["unique"] > row["total"]:
                        raise ValueError("unique issues exceed total matches")
    elif kind in ("issues_after_filter_panhard", "issues_after_filter_pure_random"):
        from .instrumented_analyzers import ANALYZERS

        steps, stop = data["steps"], data["stop_count"]
        if steps is None and stop is None:
            return
        if not steps or type(stop) is not int or stop not in [s["remaining_count"] for s in steps]:
            raise ValueError("invalid Panhard stop count")
        for step in steps:
            if kind == "issues_after_filter_panhard" and not all(math.isfinite(step[k]) for k in ("score", "residual")):
                raise ValueError("invalid Panhard measurement")
            for tool, _, _ in ANALYZERS:
                counts = step["issues"][tool]
                if (any(type(counts[k]) is not int or counts[k] < 0 for k in ("files", "total", "unique"))
                        or counts["files"] != step["remaining_count"] or counts["unique"] > counts["total"]):
                    raise ValueError("invalid issue counts")
    elif kind == "coverage_with_filter_fast":
        from .coverage_with_filter_fast import BUDGET_PERCENTS, FILTER_DRAWS, PLOT_ROWS

        size = data["dataset_size"]
        if type(size) is not int or size < 1:
            raise ValueError("invalid dataset size")
        whole = column == "coverage"
        if not whole:
            section = "adequacy" if column == "adequacy" else "budgets"
            if set(data) != {"dataset_size", section}:
                raise ValueError("unexpected FAST coverage section")
        for tool, _, _ in PLOT_ROWS:
            if whole or column == "adequacy":
                for metric in ("line", "mcdc", "joint"):
                    counts = data["adequacy"][tool][metric]
                    if not whole and (not isinstance(counts, list) or len(counts) != FILTER_DRAWS):
                        raise ValueError("incomplete adequacy results")
                    if any(type(n) is not int or not 0 <= n <= size for n in counts):
                        raise ValueError("invalid adequacy count")
            if column != "adequacy" and tool != "both":
                for pct in BUDGET_PERCENTS:
                    samples = data["budgets"][tool][str(pct)]
                    if not whole and (not isinstance(samples, list) or len(samples) != 1):
                        raise ValueError("expected one budget sample")
                    for draw in samples:
                        for metric in ("line", "mcdc"):
                            if not math.isfinite(float(draw[metric])):
                                raise ValueError("invalid coverage")
    else:
        runs = data["runs"] if kind == "score_for_random_filter" else [data]
        for run in runs:
            for step in run["steps"] or ():
                int(step["remaining_count"])
                if kind.startswith("coverage_"):
                    if kind == "coverage_with_filter_panhard":
                        for field in ("score", "residual"):
                            float(step[field])
                    for measurements in step["coverage"].values():
                        float(measurements["line"])
                        float(measurements["mcdc"])
                else:
                    if kind in REPEATED_SCORE_TYPES:
                        for name in dict.fromkeys(("panhard-measure", *experiment.tools)):
                            score(step["measures"][name])
                        score({"value": step["measures"]["panhard-measure"]["residual"]})
                    else:
                        score(step["measures"][column])


def _merge_fast_coverage(dataset, found):
    from .coverage_with_filter_fast import ANALYZERS, BUDGET_PERCENTS, DRAW_PARTS

    parts = {column: value for (ds, column), value in found.items() if ds == dataset and value is not None}
    whole = parts.pop("coverage", None)
    if not parts:
        return whole
    sizes = {part["dataset_size"] for part in parts.values()}
    if len(sizes) != 1:
        raise ValueError("inconsistent FAST dataset sizes")
    draws = [parts[name]["budgets"] for name in DRAW_PARTS if name in parts]
    result = dict(dataset_size=sizes.pop(), budgets={
        tool: {str(p): [draw[tool][str(p)][0] for draw in draws] for p in BUDGET_PERCENTS}
        for tool, _, _ in ANALYZERS
    }, adequacy=parts.get("adequacy", {}).get("adequacy", {}))
    missing = len(DRAW_PARTS) + 1 - len(parts)
    if missing:
        result["missing_jobs"] = missing
    if whole is not None and whole != result:
        raise ValueError("conflicting whole and split FAST coverage results")
    return result


def collect_cells(experiment: Experiment, directory: Path, *, job: Measurement | None = None,
                  batch_ids: set[str] | None = None) -> dict:
    # Validate even retired coordinates against the original layout, but never
    # return their cells or compare their embedded readings across retries.
    layout = experiment
    if experiment.type in ("score_per_measure", "measure_per_set", "score_for_panhard", "score_for_pure_random"):
        layout = replace(experiment, tools=checkpoint_columns(experiment.tools))
    retired = set(layout.tools) - set(experiment.tools)
    jobs = measurements(layout)
    split_fast = experiment.type == "coverage_with_filter_fast" and experiment.parallelize
    if experiment.type in REPEATED_SCORE_TYPES or split_fast:
        jobs.extend(ci_measurements(layout))
    expected = {}
    for measurement in jobs:
        for cell in measurement.cells():
            expected.setdefault(cell, {})[measurement.id] = measurement
    found = {}
    for path in sorted(directory.glob(f"**/{experiment.id}/*.json")):
        if batch_ids is not None:
            artifact = path.relative_to(directory).parts[0]
            if not artifact.startswith("cells-") or artifact.removeprefix("cells-") not in batch_ids:
                continue
        record = json.loads(path.read_text())
        if record["experiment"] != experiment.id:
            raise ValueError(f"unexpected experiment in {path}")
        dataset, column, value = record["dataset"], record["column"], record["payload"]
        legacy = "measurement" not in record and "cluster" in record
        # Old single traces may use dataset numbers retired before seeded jobs.
        if (experiment.type == "score_for_panhard"
                and (legacy or ".seed-" not in str(record.get("measurement", "")))
                and (value is None or (isinstance(value, dict) and "steps" in value and "seed" not in value))):
            continue
        columns = (column,)
        if legacy and experiment.type == TIMING_TYPE and column == "coverage":
            columns = ("panhard", "fast")
        for result_column in columns:
            key = dataset, result_column
            if key not in expected or (not legacy and record.get("measurement") not in expected[key]):
                raise ValueError(f"unexpected result coordinates in {path}")
            if result_column in retired:
                continue
            if value is not None and not isinstance(value, dict):
                raise ValueError(f"invalid result in {path}")
            try:
                if retired and experiment.type in ("score_for_panhard", "score_for_pure_random"):
                    for run in seed_runs(value):
                        for step in run["steps"] or ():
                            step["measures"].pop(RETIRED_MEASURE, None)
                validate_payload(experiment, result_column, value)
                if not legacy and value is not None:
                    seed = expected[key][record["measurement"]].seed
                    if seed is not None and [r["seed"] for r in seed_runs(value)] != [seed]:
                        raise ValueError(f"expected a single draw for seed {seed}")
            except (KeyError, TypeError, AttributeError, ValueError) as exc:
                raise ValueError(f"invalid payload in {path}: {exc}") from exc
            if key in found and experiment.type in REPEATED_RANDOM_TYPES:
                value = merge_runs(found[key], value)
            elif key in found and value != found[key]:
                raise ValueError(f"conflicting result for {key} in {path}")
            found[key] = value
    if split_fast:
        if job is not None:
            return {key: found.get(key) for key in job.cells()}
        return {(ds, "coverage"): _merge_fast_coverage(ds, found) for ds in experiment.datasets}
    return {key: found.get(key) for key in expected if key[1] not in retired}
