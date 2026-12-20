"""Expand an experiment into independently runnable measurements."""

from dataclasses import dataclass, replace

from .config import Experiment, FASTR_ALGORITHMS, TIMING_TYPE, random_seeds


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
    columns = exp.tools
    if exp.type == TIMING_TYPE:
        columns = ("panhard", "fast")
    elif exp.type == "score_for_fastr":
        columns = FASTR_ALGORITHMS
    elif exp.type == "score_for_panhard" and not columns:
        columns = ("panhard-measure",)

    separate = exp.type in ("score_per_measure", "measure_per_set", TIMING_TYPE)
    groups = [(column,) for column in columns] if separate else [columns]
    jobs = []
    for dataset in exp.datasets:
        for group in groups:
            jobs.append(Measurement(f"{exp.id}.{len(jobs) + 1}", (dataset,), group))
    return jobs

def ci_measurements(exp: Experiment):
    if exp.type == "mutations":
        return
    for job in measurements(exp):
        if exp.type == "coverage_with_filter_fast" and exp.parallelize:
            from .coverage_with_filter_fast import DRAW_PARTS

            for part in (*DRAW_PARTS, "adequacy"):
                yield replace(job, id=f"{exp.id}.{part}", columns=(part,))
        elif exp.type == "score_for_pure_random":
            for seed in random_seeds(exp):
                yield replace(job, id=f"{job.id}.seed-{seed}", seed=seed)
        else:
            yield job
