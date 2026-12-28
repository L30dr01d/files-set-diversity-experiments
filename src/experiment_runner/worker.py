import fcntl
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import REPEATED_RANDOM_TYPES, ConfigError, Experiment, PURE_RANDOM_TYPES, TIMING_TYPE, random_seeds
from .coverage_with_filter_fast import run_coverage_with_filter_fast
from .coverage_with_filter_panhard import run_coverage_with_filter_panhard
from .measurements import Measurement
from .paths import dataset_dir, load_score
from .results import collect_cells, for_seed, merge_runs, subset_digest, validate_payload, write_cell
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
    elif exp.type == "coverage_with_filter_fast":
        result = run_coverage_with_filter_fast(subset, root, part=column, **options)
    else:
        result = run_coverage_with_filter_panhard(subset, root, ranking=exp.options["ranking"], **options)[dataset]
    return dict.fromkeys(columns, result)


def _run_seeded(exp, job, dataset, root, directory, scratch):
    from . import pure_random

    directory.mkdir(parents=True, exist_ok=True)
    base_id = job.id.rsplit(".seed-", 1)[0] if job.seed is not None else job.id
    with (directory / f"{base_id}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cells = collect_cells(exp, directory)
        data = merge_runs(*(cells[dataset, col] for col in job.columns))
        completed = {run["seed"] for run in data["runs"]}
        if completed:
            initial = data["runs"][0]["steps"][0]
            paths = [p for p in dataset_dir(root, dataset).iterdir() if p.is_file()]
            digest = initial.get("subset_digest")
            if len(paths) != initial["remaining_count"] or (digest and subset_digest(paths) != digest):
                raise ValueError(f"{dataset}: initial set differs from saved runs")
        matches = None
        requested = random_seeds(exp) if job.seed is None else (job.seed,)
        pending = [seed for seed in requested if seed not in completed]
        for seed in pending:
            if exp.type == "issues_after_filter_pure_random" and matches is None:
                paths = pure_random.filter_dir(dataset_dir(root, dataset), seed=seed).steps[0].remaining
                matches = {tool: pure_random.collect_matches(tool, paths, scratch)
                           for tool, _, _ in pure_random.ANALYZERS}
            if exp.type == "score_for_panhard":
                trace = run_score_for_panhard(
                    replace(exp, datasets=(dataset,)), root, ranking=exp.options["ranking"],
                    seed=seed, output_dir=scratch, render=False,
                )[dataset]
                if trace["steps"] is None:
                    raise TimeoutError(f"{dataset}: Panhard filter timed out for seed {seed}")
                run = {**trace, "seed": seed}
            else:
                run = pure_random.run_dataset(exp, dataset, root, scratch, seed=seed, matches=matches)
            validate_payload(exp, job.columns[0], run)
            data = merge_runs(data, run)
            for col in job.columns:
                write_cell(directory, exp, job, dataset, col, for_seed(data, job.seed))
        # Repair a partially written final seed across report columns.
        for col in job.columns:
            if not pending and for_seed(cells[dataset, col], job.seed) != for_seed(data, job.seed):
                write_cell(directory, exp, job, dataset, col, for_seed(data, job.seed))


def run_worker(exp: Experiment, job: Measurement, root: Path, directory: Path) -> None:
    for dataset in job.datasets:
        try:
            with TemporaryDirectory() as scratch:
                if exp.type in REPEATED_RANDOM_TYPES:
                    _run_seeded(exp, job, dataset, root, directory, Path(scratch))
                    continue
                results = compute_measurement(exp, dataset, job.columns, root, Path(scratch))
        except (ConfigError, ImportError):
            raise
        except Exception as exc:
            print(f"{job.id} / {dataset}: {exc}", file=sys.stderr, flush=True)
            if exp.type in REPEATED_RANDOM_TYPES:
                raise
            results = dict.fromkeys(job.columns)
        for column in job.columns:
            write_cell(directory, exp, job, dataset, column, results[column])
