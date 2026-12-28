import fcntl
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import REPEATED_RANDOM_TYPES, ConfigError, Experiment, PURE_RANDOM_TYPES, TIMING_TYPE, random_seeds
from .coverage_with_filter_fast import run_coverage_with_filter_fast
from .coverage_with_filter_panhard import run_coverage_with_filter_panhard
from .measurements import Measurement, measurement_index
from .paths import dataset_dir, load_score
from .results import cell_path, collect_cells, for_seed, merge_runs, subset_digest, validate_payload, write_cell
from .score_for_fastr import run_score_for_fastr
from .score_for_panhard import run_score_for_panhard
from .score_for_random_filter import run_score_for_random_filter
from .score_per_measure import measure_dataset


def compute_measurement(exp, dataset, columns, root, scratch, *, strict=False):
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
        result = run_coverage_with_filter_fast(subset, root, part=column, require_profiles=strict, **options)
    else:
        result = run_coverage_with_filter_panhard(subset, root, ranking=exp.options["ranking"], **options)[dataset]
    return dict.fromkeys(columns, result)


def _missing_scores(step):
    return any(m["value"] is None or ("residual" in m and m["residual"] is None)
               for m in step.get("measures", {}).values())


def _complete_trace(run):
    return bool(run["steps"]) and not any(_missing_scores(step) for step in run["steps"])


def _completed_calculation(kind, payload):
    """Check calculation outputs, leaving optional timing and memory fields alone."""
    if not payload:
        return False
    if kind in ("score_per_measure", "measure_per_set"):
        return payload["value"] is not None
    if kind == TIMING_TYPE:
        return all(value is not None for value in payload.values())
    if kind == "score_for_fastr":
        return all(not _missing_scores(step) for step in payload.values())
    if kind == "score_for_random_filter":
        return bool(payload["runs"]) and all(_complete_trace(run) for run in payload["runs"])
    if "steps" in payload:
        return _complete_trace(payload)
    return True


def _check_initial_set(root, dataset, run):
    initial = run["steps"][0]
    paths = [p for p in dataset_dir(root, dataset).iterdir() if p.is_file()]
    digest = initial.get("subset_digest")
    if len(paths) != initial["remaining_count"] or (digest and subset_digest(paths) != digest):
        raise ValueError(f"{dataset}: initial set differs from saved runs")


def completed_slots(exp, slots, root, directory):
    """Only skip restored draws with every column and preview available."""
    if exp.type not in REPEATED_RANDOM_TYPES:
        return []
    jobs = measurement_index(exp)
    cells = collect_cells(exp, directory)
    completed = []
    for index, key in enumerate(slots):
        job = jobs[key]
        if not (directory / f"{job.id}.html").is_file():
            continue
        expected = set(random_seeds(exp)) if job.seed is None else {job.seed}
        for dataset, col in job.cells():
            data = for_seed(cells[dataset, col], job.seed)
            if not data or {r["seed"] for r in data["runs"] if _complete_trace(r)} != expected:
                break
            _check_initial_set(root, dataset, data["runs"][0])
        else:
            completed.append(index)
    return completed


def _run_seeded(exp, job, dataset, root, directory, scratch, strict):
    from . import pure_random

    directory.mkdir(parents=True, exist_ok=True)
    base_id = job.id.rsplit(".seed-", 1)[0] if job.seed is not None else job.id
    with (directory / f"{base_id}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cells = collect_cells(exp, directory)
        data = merge_runs(*(cells[dataset, col] for col in job.columns))
        if strict:
            data["runs"] = [r for r in data["runs"] if _complete_trace(r)]
        completed = {run["seed"] for run in data["runs"]}
        if completed:
            _check_initial_set(root, dataset, data["runs"][0])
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
            if strict and not _complete_trace(run):
                raise RuntimeError(f"{dataset}: incomplete calculation for seed {seed}")
        # Repair a partially written final seed across report columns.
        for col in job.columns:
            if not pending and for_seed(cells[dataset, col], job.seed) != for_seed(data, job.seed):
                write_cell(directory, exp, job, dataset, col, for_seed(data, job.seed))


def run_worker(exp: Experiment, job: Measurement, root: Path, directory: Path, *, strict=False) -> None:
    failures = []
    for dataset in job.datasets:
        try:
            with TemporaryDirectory() as scratch:
                if exp.type in REPEATED_RANDOM_TYPES:
                    _run_seeded(exp, job, dataset, root, directory, Path(scratch), strict)
                    continue
                options = {"strict": True} if strict else {}
                results = compute_measurement(exp, dataset, job.columns, root, Path(scratch), **options)
        except Exception as exc:
            if strict:
                # A failed draw may have already checkpointed some valid columns.
                for column in job.columns:
                    if not cell_path(directory, exp, job, dataset, column).exists():
                        write_cell(directory, exp, job, dataset, column, None)
                raise
            if isinstance(exc, (ConfigError, ImportError)) or exp.type in REPEATED_RANDOM_TYPES:
                raise
            print(f"{job.id} / {dataset}: {exc}", file=sys.stderr, flush=True)
            results = dict.fromkeys(job.columns)
        for column in job.columns:
            write_cell(directory, exp, job, dataset, column, results[column])
            if strict and not _completed_calculation(exp.type, results[column]):
                failures.append(f"{dataset}/{column}")
    if failures:
        raise RuntimeError("incomplete calculations: " + ", ".join(failures))
