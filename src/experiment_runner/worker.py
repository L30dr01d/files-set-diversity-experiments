import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import ConfigError, Experiment, PURE_RANDOM_TYPES, TIMING_TYPE
from .coverage_with_filter import run_coverage_with_filter
from .coverage_with_filter_panhard import run_coverage_with_filter_panhard
from .measurements import Measurement
from .paths import dataset_dir, load_score
from .results import write_cell
from .score_for_fastr import run_score_for_fastr
from .score_for_panhard import run_score_for_panhard
from .score_for_random_filter import run_score_for_random_filter
from .score_per_measure import measure_dataset


def compute_measurement(exp, dataset, columns, root, scratch):
    """Return report columns from one calculation on the selected dataset."""
    options = dict(output_dir=scratch, render=False)
    subset = replace(exp, datasets=(dataset,))
    column = columns[0]
    if exp.type in ("score_per_measure", "measure_per_set"):
        result = measure_dataset(dataset_dir(root, dataset), score_fn=load_score(column))
    elif exp.type == "score_for_fastr":
        return run_score_for_fastr(subset, root, **options)[dataset]
    elif exp.type == "score_for_random_filter":
        result = run_score_for_random_filter(subset, root, **options)[dataset]
    elif exp.type == "score_for_panhard":
        result = run_score_for_panhard(subset, root, ranking=exp.options["ranking"], **options)[dataset]
    elif exp.type in PURE_RANDOM_TYPES:
        from .pure_random import run_dataset

        result = run_dataset(exp, dataset, root, scratch)
    elif exp.type == TIMING_TYPE:
        from .timing_panhard_vs_fast_adequate import run_timing

        result = run_timing(exp, dataset, root, scratch, column)
    elif exp.type == "issues_after_filter_fast":
        from .issues_after_filter_fast import run_issues_after_filter_fast

        result = run_issues_after_filter_fast(subset, root, output_dir=scratch)
    elif exp.type == "issues_after_filter_panhard":
        from .issues_after_filter_panhard import run_issues_after_filter_panhard

        result = run_issues_after_filter_panhard(subset, root, output_dir=scratch)
    elif exp.type == "coverage_with_filter":
        result = run_coverage_with_filter(subset, root, **options)
    else:
        result = run_coverage_with_filter_panhard(subset, root, ranking=exp.options["ranking"], **options)[dataset]
    return dict.fromkeys(columns, result)


def run_worker(exp: Experiment, job: Measurement, root: Path, directory: Path) -> None:
    for dataset in job.datasets:
        try:
            with TemporaryDirectory() as scratch:
                results = compute_measurement(exp, dataset, job.columns, root, Path(scratch))
        except (ConfigError, ImportError):
            raise
        except Exception as exc:
            print(f"{job.id} / {dataset}: {exc}", file=sys.stderr, flush=True)
            results = dict.fromkeys(job.columns)
        for column in job.columns:
            write_cell(directory, exp, job, dataset, column, results[column])
