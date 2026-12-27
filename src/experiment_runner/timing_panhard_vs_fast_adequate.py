import sys
from time import perf_counter

import panhard_filter
import panhard_optimized
from fast_filter.suite import list_test_files

from .coverage_with_filter_fast import _default_adequate, _stored_profiles, prepare_adequate_inputs
from .instrumented_analyzers import DESIGN_TIMEOUT_SECONDS, default_run_file, ensure_analyzers
from .paths import dataset_dir
from .score_for_panhard import timed_panhard_filter


def run_timing(experiment, dataset, root, scratch, tool, *, clock=perf_counter):
    paths = [p.resolve() for p in list_test_files(dataset_dir(root, dataset))
             if p.suffix.lower() == ".sv"]
    if tool in ("panhard", "panhard-optimized"):
        if len(paths) < 2:
            raise ValueError(f"Panhard requires at least two SystemVerilog files in {dataset}")
        implementation = panhard_optimized if tool == "panhard-optimized" else panhard_filter
        start = clock()
        trace = timed_panhard_filter(paths, experiment.options["ranking"], filter_fn=implementation.filter_paths)
        elapsed = clock() - start
        return dict(panhard_seconds=elapsed if trace is not None else None)
    if tool != "fast":
        raise ValueError(f"unknown timing tool: {tool}")

    try:
        preparation, filtering = _time_fast(paths, dataset, scratch, clock)
    except Exception as exc:
        print(f"FAST timing failed for {dataset}: {exc}", file=sys.stderr, flush=True)
        preparation = filtering = None
    return dict(preparation_seconds=preparation, filter_seconds=filtering)


def _time_fast(paths, dataset, scratch, clock):
    ensure_analyzers()
    start = clock()
    profiles = _stored_profiles("verilator", paths, default_run_file, scratch, DESIGN_TIMEOUT_SECONDS)
    if any(profile is None for profile in profiles):
        raise RuntimeError(f"incomplete Verilator coverage for {dataset}")
    suite, whitebox, has_hits = prepare_adequate_inputs(
        paths, {"verilator": profiles}, "line", scratch / "adequate"
    )
    prepared = clock()
    selected = _default_adequate(suite, whitebox) if has_hits else []
    finished = clock()

    # Verify the selection against the measured profiles outside the benchmark.
    selected_ids = set(selected)
    if not selected_ids.issubset(range(1, len(paths) + 1)):
        raise ValueError("FAST returned an invalid file ID")
    covered, original = set(), set()
    with whitebox.open() as rows:
        for index, row in enumerate(rows, 1):
            hits = row.split()
            original.update(hits)
            if index in selected_ids:
                covered.update(hits)
    if covered != original:
        raise ValueError("FAST selection lost Verilator line coverage")
    return prepared - start, finished - prepared
