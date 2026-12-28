from __future__ import annotations

import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from heapq import merge
from math import ceil, floor
from pathlib import Path

from experiment_runner.plot_numbers import format_matplotlib
from experiment_runner.config import Experiment
from experiment_runner.instrumented_analyzers import (
    ANALYZERS,
    DESIGN_TIMEOUT_SECONDS,
    RunFile,
    RunSet,
    default_run_file,
    default_run_set,
    ensure_analyzers,
)
from experiment_runner.paths import dataset_dir
from experiment_runner.timeout import call_timed
from fast_filter.suite import list_test_files, write_suite_file

BUDGET_PERCENTS = (100, 75, 50, 25)
FILTER_DRAWS = 10
DRAW_PARTS = tuple(f"draw-{i + 1}" for i in range(FILTER_DRAWS))
ReduceFn = Callable[[Path, str, float], list[str]]
AdequateFn = Callable[[Path, Path], list[int]]
PLOT_ROWS = (*reversed(ANALYZERS), ("both", "Both tools", "#9467bd"))
GOALS = (("line", "Line"), ("mcdc", "MC/DC"), ("joint", "Line + MC/DC"))


def plot_coverage_bars(results: dict, experiment: Experiment, dataset_size: int):
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator

    fig = plt.figure(figsize=(15, 11), constrained_layout=True)
    grid = fig.add_gridspec(3, 3)
    fig.suptitle(f"{experiment.title} ({experiment.datasets[0]})")
    files_kept_panels = []
    scale_groups = [files_kept_panels]
    for row, (tool, label, color) in enumerate(PLOT_ROWS):
        for col, (metric, title) in enumerate(GOALS):
            adequate = metric == "joint"
            if tool == "both" and not adequate:
                continue
            ax = fig.add_subplot(grid[col, row])
            if adequate:
                samples = [[100 * n / dataset_size for n in results["adequacy"][tool][goal]
                            if dataset_size] for goal, _ in GOALS]
                labels = [name for _, name in GOALS]
                files_kept_panels.append((ax, samples))
                ax.set(title=f"{label} · Adequacy", ylabel="Files kept (%)")
            else:
                samples = [[draw[metric] for draw in results["budgets"][tool][str(p)]]
                           for p in BUDGET_PERCENTS]
                labels = [f"{p}%" for p in BUDGET_PERCENTS]
                scale_groups.append([(ax, samples)])
                ax.set(title=f"{label} · {title}", ylabel="Coverage (%)")
            ax.boxplot(samples, whis=(0, 100), showmeans=True, patch_artist=True,
                       boxprops={"facecolor": color}, medianprops={"color": "black"})
            ax.set_xticks(range(1, len(labels) + 1), labels)
            ax.grid(axis="y", alpha=0.3)
    for panels in scale_groups:
        values = [value for _, samples in panels for draws in samples for value in draws]
        if not values:
            continue
        low, high = min(values), max(values)
        padding = max(0.5, 0.05 * (high - low))
        limits = floor(low - padding), ceil(high + padding)
        for ax, _ in panels:
            ax.set_ylim(*limits)
            ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    return format_matplotlib(fig)


def _default_reduce(files_dir: Path, algo: str, percent: float) -> list[str]:
    from fast_filter import reduce

    return reduce(files_dir, algo, percent)


def _default_adequate(suite_path: Path, whitebox_path: Path) -> list[int]:
    # A singleton goal with hits has one solution; FAST-R projects it to zero dimensions.
    with suite_path.open() as stream:
        next(stream)
        if next(stream, None) is None:
            return [1]
    import fastr_adequate

    selected = fastr_adequate.fastPlusPlus(str(suite_path), str(whitebox_path))[3]
    return [int(tc_id) for tc_id in selected]


def _stored_profiles(
    analyzer: str,
    paths: Sequence[Path],
    run_file: RunFile,
    profile_root: Path,
    timeout: float,
) -> list[Path | None]:
    hits = []
    for source in paths:
        directory = profile_root / analyzer / source.name
        directory.mkdir(parents=True, exist_ok=True)
        print(f"coverage: {analyzer} {source.name}", file=sys.stderr, flush=True)
        hits.append(call_timed(
            run_file, (analyzer, source, directory), timeout=timeout,
            memory_bytes=None, raise_errors=True,
        ))
    return hits


def _tokens(path: Path | None, goal: str, prefix: str) -> Iterator[str]:
    if path is None:
        return
    with path.open(encoding="utf-8") as stream:
        for row in stream:
            token = row.rstrip("\n")
            if goal == "joint" or token.startswith("L" if goal == "line" else "M"):
                yield token[:1] + prefix + token[1:]


def prepare_adequate_inputs(paths, sources, goal, directory):
    directory.mkdir(parents=True, exist_ok=True)
    suite = directory / "suite.txt"
    whitebox = directory / "whitebox.txt"
    write_suite_file(list(paths), suite)
    has_hits = False
    with whitebox.open("w", encoding="utf-8") as output:
        for per_file in zip(*sources.values(), strict=True):
            groups = (
                _tokens(path, goal, f"{name}:" if len(sources) > 1 else "")
                for name, path in zip(sources, per_file, strict=True)
            )
            separator = ""
            for token in merge(*groups):
                output.write(separator + token)
                separator = " "
                has_hits = True
            output.write("\n")
    return suite, whitebox, has_hits


def adequate_draws(paths, sources, goal, adequate_fn, directory):
    suite, whitebox, has_hits = prepare_adequate_inputs(paths, sources, goal, directory)
    for _ in range(FILTER_DRAWS):
        selected = adequate_fn(suite, whitebox) if has_hits else []
        for tc_id in selected:
            if not 1 <= int(tc_id) <= len(paths):
                raise ValueError(f"selection id {tc_id} out of range")
        yield [paths[int(tc_id) - 1] for tc_id in selected]


def _adequate_counts(
    paths: Sequence[Path],
    stored: Mapping[str, Sequence[Path | None]],
    adequate_fn: AdequateFn,
    work: Path,
) -> dict[str, dict[str, list[int]]]:
    counts = {}
    for tool in [*stored, "both"]:
        sources = stored if tool == "both" else {tool: stored[tool]}
        counts[tool] = {}
        for goal in ("line", "mcdc", "joint"):
            draws = adequate_draws(paths, sources, goal, adequate_fn, work / tool / goal)
            counts[tool][goal] = [len(draw) for draw in draws]
    return counts


def _write_figure(
    results: dict, experiment: Experiment, output_dir: Path, dataset_size: int
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig = plot_coverage_bars(results, experiment, dataset_size)
    output_dir.mkdir(parents=True, exist_ok=True)
    png = output_dir / f"{experiment.id}.png"
    try:
        fig.savefig(png, dpi=180)
        fig.savefig(png.with_suffix(".svg"))
    finally:
        plt.close(fig)
    if not png.is_file():
        raise RuntimeError(f"PNG not written: {png}")
    if not png.with_suffix(".svg").is_file():
        raise RuntimeError(f"SVG not written: {png.with_suffix('.svg')}")


def _budget_samples(files_dir, paths, profile_root, draws, reduce_fn, run_set, timeout):
    paths_by_name = {path.name: path for path in paths}
    budgets: dict[str, dict[str, list[dict[str, float]]]] = {
        tool: {} for tool, _, _ in ANALYZERS
    }
    for percent in BUDGET_PERCENTS:
        category = str(percent)
        for samples in budgets.values():
            samples[category] = []
        for draw in draws:
            selected = paths
            if percent != 100:
                names = reduce_fn(files_dir, "FAST++", percent)
                try:
                    selected = [paths_by_name[name] for name in names]
                except KeyError as exc:
                    raise ValueError(f"unknown kept basename: {exc.args[0]}") from exc
            for tool, samples in budgets.items():
                draw_dir = profile_root / "budgets" / str(percent) / str(draw) / tool
                samples[category].append(run_set(tool, selected, draw_dir, timeout))
    return budgets


def run_coverage_with_filter_fast(
    experiment: Experiment,
    root: Path,
    *,
    output_dir: Path,
    render: bool = True,
    part: str = "coverage",
    require_profiles: bool = False,
    run_file: RunFile = default_run_file,
    run_set: RunSet = default_run_set,
    reduce_fn: ReduceFn | None = None,
    adequate_fn: AdequateFn | None = None,
    timeout: float = DESIGN_TIMEOUT_SECONDS,
) -> dict:
    if len(experiment.datasets) != 1:
        raise ValueError("coverage_with_filter_fast requires exactly one dataset")
    if part != "coverage" and (render or part not in (*DRAW_PARTS, "adequacy")):
        raise ValueError(f"invalid FAST coverage part or render mode: {part}")
    if reduce_fn is None:
        reduce_fn = _default_reduce
    if adequate_fn is None:
        adequate_fn = _default_adequate
    if run_file is default_run_file or run_set is default_run_set:
        ensure_analyzers()

    dataset_name = experiment.datasets[0]
    files_dir = dataset_dir(root, dataset_name)
    paths = list_test_files(files_dir)
    profile_root = output_dir / "profiles" / dataset_name
    if part != "adequacy":
        draws = range(FILTER_DRAWS) if part == "coverage" else (DRAW_PARTS.index(part),)
        budgets = _budget_samples(files_dir, paths, profile_root, draws, reduce_fn, run_set, timeout)
    if part in DRAW_PARTS:
        return {"budgets": budgets, "dataset_size": len(paths)}

    stored = {
        tool: _stored_profiles(tool, paths, run_file, profile_root, timeout)
        for tool, _, _ in ANALYZERS
    }
    if require_profiles and any(path is None for profiles in stored.values() for path in profiles):
        raise TimeoutError(f"{dataset_name}: incomplete FAST adequacy profiles")
    counts = _adequate_counts(
        paths, stored, adequate_fn, output_dir / "adequate" / dataset_name
    )
    if part == "adequacy":
        return {"adequacy": counts, "dataset_size": len(paths)}
    results = {"budgets": budgets, "adequacy": counts}
    if not render:
        return {**results, "dataset_size": len(paths)}
    _write_figure(results, experiment, output_dir, len(paths))
    return results
