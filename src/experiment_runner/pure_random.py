"""Measurements on a reproducible sequence of randomly reduced file sets."""

from pathlib import Path
from tempfile import TemporaryDirectory

from panhard_filter.filter import rank_set
from pure_random_filter import filter_dir

from .instrumented_analyzers import ANALYZERS, DESIGN_TIMEOUT_SECONDS, default_run_set, ensure_analyzers
from .issues_after_filter_fast import issue_counts
from .issues_after_filter_panhard import collect_matches
from .paths import dataset_dir, load_score
from .results import subset_digest
from .score_for_fastr import stage_kept
from .score_for_panhard import PANHARD
from .score_per_measure import measure_dataset
from .timeout import call_timed


def _score_and_residual(paths):
    score, residual, _ = rank_set([p.resolve() for p in paths], ranking="dpi")
    return score, residual


def panhard_values(paths):
    result = call_timed(_score_and_residual, (paths,))
    return (None, None) if result is None else result


def run_dataset(exp, dataset, root, scratch, *, seed=None, matches=None):
    directory = dataset_dir(root, dataset)
    if seed is None:
        seed = exp.options.get("seed", 0)
    trace = filter_dir(directory, seed=seed, dont_stop=True)
    steps = []
    if exp.type == "score_for_pure_random":
        scorers = {name: load_score(name) for name in exp.tools if name != PANHARD}
    elif matches is None:
        ensure_analyzers()
    if exp.type == "issues_after_filter_pure_random" and matches is None:
        matches = {tool: collect_matches(tool, trace.steps[0].remaining, scratch)
                   for tool, _, _ in ANALYZERS}
    for index, step in enumerate(trace.steps):
        paths = step.remaining
        row = dict(remaining_count=len(paths), subset_digest=subset_digest(paths))
        if exp.type == "issues_after_filter_pure_random":
            row["issues"] = {tool: issue_counts(paths, ids) for tool, ids in matches.items()}
        elif exp.type == "coverage_with_filter_pure_random":
            row["coverage"] = {
                tool: default_run_set(tool, paths, scratch / str(index) / tool, DESIGN_TIMEOUT_SECONDS)
                for tool, _, _ in ANALYZERS
            }
        else:
            score, residual = panhard_values(paths)
            measures = {PANHARD: dict(value=score, residual=residual)}
            with TemporaryDirectory(dir=scratch) as tmp:
                staged = Path(tmp)
                stage_kept(directory, [p.name for p in paths], staged)
                for name, scorer in scorers.items():
                    measures[name] = measure_dataset(staged, score_fn=scorer)
            row["measures"] = measures
        steps.append(row)
    return dict(seed=seed, stop_count=trace.stop_count, steps=steps)
