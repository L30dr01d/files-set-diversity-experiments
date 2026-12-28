"""Expand an experiment into independently runnable measurements."""

from dataclasses import dataclass, replace

from .config import Experiment, FASTR_ALGORITHMS, REPEATED_SCORE_TYPES, TIMING_TYPE, random_seeds

RETIRED_MEASURE = "levassor-v3"
TIMING_COLUMNS = ("panhard-optimized", "fast", "panhard")


def checkpoint_columns(columns: tuple[str, ...]) -> tuple[str, ...]:
    """Keep the retired slot before v4 in both job IDs and grouped cell filenames."""
    if "levassor-v4" not in columns or RETIRED_MEASURE in columns:
        return columns
    index = columns.index("levassor-v4")
    return (*columns[:index], RETIRED_MEASURE, *columns[index:])


@dataclass(frozen=True)
class Measurement:
    id: str
    datasets: tuple[str, ...]
    columns: tuple[str, ...]
    seed: int | None = None

    def cells(self):
        for dataset in self.datasets:
            for column in self.columns:
                yield dataset, column


def measurements(exp: Experiment) -> list[Measurement]:
    if exp.type == "mutations":
        return [Measurement(exp.id, exp.datasets, ("mutations",))]
    if exp.type.startswith(("coverage_", "issues_after_filter_")):
        return [Measurement(exp.id, exp.datasets, ("coverage",))]
    if exp.type == TIMING_TYPE:
        jobs = []
        for i, dataset in enumerate(exp.datasets):
            # Original and FAST checkpoints already use the odd and even IDs.
            suffixes = {"panhard": 2 * i + 1, "fast": 2 * i + 2, "panhard-optimized": f"optimized.{i}"}
            for column in TIMING_COLUMNS:
                jobs.append(Measurement(f"{exp.id}.{suffixes[column]}", (dataset,), (column,)))
        return jobs
    columns = exp.tools
    if exp.type == "score_for_fastr":
        columns = FASTR_ALGORITHMS
    elif exp.type == "score_for_panhard" and not columns:
        columns = ("panhard-measure",)

    separate = exp.type in ("score_per_measure", "measure_per_set")
    groups = [(column,) for column in checkpoint_columns(columns)] if separate else [columns]
    jobs = []
    for i, dataset in enumerate(exp.datasets):
        for j, group in enumerate(groups, start=1):
            if separate and group[0] not in columns:
                continue
            jobs.append(Measurement(f"{exp.id}.{i * len(groups) + j}", (dataset,), group))
    return jobs


def ci_measurements(exp: Experiment):
    if exp.type == "mutations":
        return
    for job in measurements(exp):
        if exp.type == "coverage_with_filter_fast" and exp.parallelize:
            from .coverage_with_filter_fast import DRAW_PARTS

            for part in (*DRAW_PARTS, "adequacy"):
                yield replace(job, id=f"{exp.id}.{part}", columns=(part,))
        elif exp.type in REPEATED_SCORE_TYPES:
            for seed in random_seeds(exp):
                yield replace(job, id=f"{job.id}.seed-{seed}", seed=seed)
        else:
            yield job
