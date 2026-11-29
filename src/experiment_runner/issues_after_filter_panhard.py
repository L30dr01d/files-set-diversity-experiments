from tempfile import TemporaryDirectory
from pathlib import Path

from fast_filter.suite import list_test_files
from panhard_filter import filter_paths

from .instrumented_analyzers import ANALYZERS, DESIGN_TIMEOUT_SECONDS, _analyzer_images, _profile_source
from .issues_after_filter_fast import diagnostic_ids, issue_counts
from .paths import dataset_dir
from .score_for_panhard import timed_panhard_filter


def collect_matches(tool, paths, output_dir):
    executable, _ = _analyzer_images(tool)
    matches = {}
    output_dir.mkdir(parents=True, exist_ok=True)
    for path in paths:
        with TemporaryDirectory(dir=output_dir) as tmp:
            directory = Path(tmp)
            diagnostics = directory / "diagnostics.txt"
            with diagnostics.open("wb") as output:
                completed = _profile_source(tool, path, directory, executable,
                                            timeout=DESIGN_TIMEOUT_SECONDS, output=output)
            if not completed:
                raise TimeoutError(f"{tool} timed out on {path}")
            matches[path] = diagnostic_ids(tool, path, diagnostics.read_text(errors="replace"))
    return matches


def run_issues_after_filter_panhard(experiment, root, *, output_dir,
                                   match_fn=collect_matches, filter_fn=filter_paths):
    dataset, = experiment.datasets
    paths = [p.resolve() for p in list_test_files(dataset_dir(root, dataset)) if p.suffix.lower() == ".sv"]
    if not paths:
        raise ValueError(f"no SystemVerilog files in {dataset}")
    ranking = experiment.type.rsplit("_", 1)[1]
    trace = timed_panhard_filter(paths, ranking, filter_fn=filter_fn)
    if trace is None:
        return {"steps": None, "stop_count": None}
    matches = {tool: match_fn(tool, paths, output_dir) for tool, _, _ in ANALYZERS}
    steps = [
        dict(remaining_count=step.remaining_count, score=step.score, residual=step.residual,
             issues={tool: issue_counts(step.remaining, ids) for tool, ids in matches.items()})
        for step in trace.steps
    ]
    return dict(stop_count=trace.stop_count, steps=steps)
