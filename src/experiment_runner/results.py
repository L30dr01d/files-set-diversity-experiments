"""Per-cell checkpoints. Artifact downloads may introduce an enclosing directory."""

import json
import math
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from .config import Experiment, TIMING_TYPE
from .measurements import Measurement, measurements


def subset_digest(paths):
    names = sorted(p.name for p in paths)
    return sha256(json.dumps(names, ensure_ascii=True).encode()).hexdigest()


def write_cell(
    directory: Path,
    experiment: Experiment,
    job: Measurement,
    dataset: str,
    column: str,
    payload: dict | None,
) -> None:
    position = job.datasets.index(dataset) * len(job.columns) + job.columns.index(column)
    target = directory / experiment.id / f"{job.id}.{position}.json"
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


def validate_payload(experiment, column, data):
    if data is None:
        return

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
        if column == "fast" and (data["preparation_seconds"] is None) != (data["filter_seconds"] is None):
            raise ValueError("incomplete FAST timing")
        for field in (("panhard_seconds",) if column == "panhard" else ("preparation_seconds", "filter_seconds")):
            value = data[field]
            if value is None:
                continue
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"invalid {field}")
    elif kind == "issues_after_filter_fast":
        from .coverage_with_filter import FILTER_DRAWS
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
    elif kind == "coverage_with_filter":
        from .coverage_with_filter import BUDGET_PERCENTS, PLOT_ROWS

        for tool, _, _ in PLOT_ROWS:
            for metric in ("line", "mcdc", "joint"):
                for count in data["adequacy"][tool][metric]:
                    if not 0 <= count <= data["dataset_size"]:
                        raise ValueError("invalid adequacy count")
            if tool != "both":
                for pct in BUDGET_PERCENTS:
                    for draw in data["budgets"][tool][str(pct)]:
                        for metric in ("line", "mcdc"):
                            float(draw[metric])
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
                    score(step["measures"][column])


def collect_cells(experiment: Experiment, directory: Path) -> dict:
    expected = {
        cell: job.id
        for job in measurements(experiment)
        for cell in job.cells()
    }
    found = {}
    for path in directory.glob(f"**/{experiment.id}/*.json"):
        record = json.loads(path.read_text())
        if record["experiment"] != experiment.id:
            raise ValueError(f"unexpected experiment in {path}")
        dataset, column, value = record["dataset"], record["column"], record["payload"]
        legacy = "measurement" not in record and "cluster" in record
        columns = (column,)
        if legacy and experiment.type == TIMING_TYPE and column == "coverage":
            columns = ("panhard", "fast")
        for result_column in columns:
            key = dataset, result_column
            if key not in expected or (not legacy and record.get("measurement") != expected[key]):
                raise ValueError(f"unexpected result coordinates in {path}")
            if value is not None and not isinstance(value, dict):
                raise ValueError(f"invalid result in {path}")
            try:
                validate_payload(experiment, result_column, value)
            except (KeyError, TypeError, AttributeError, ValueError) as exc:
                raise ValueError(f"invalid payload in {path}: {exc}") from exc
            if key in found and value != found[key]:
                raise ValueError(f"conflicting result for {key} in {path}")
            found[key] = value
    return {key: found.get(key) for key in expected}
