from __future__ import annotations

import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from experiment_runner.plot_numbers import format_matplotlib
from experiment_runner.config import Experiment
from experiment_runner.instrumented_analyzers import (
    ANALYZERS,
    DESIGN_TIMEOUT_SECONDS,
    RunSet,
    default_run_set,
    prepare_profiles,
    summarize_profiles,
)
from experiment_runner.plotting import RESIDUAL_COLOR, first_decrease_position, plot_residual, tool_color
from experiment_runner.paths import dataset_dir
from experiment_runner.score_for_fastr import list_basenames
from experiment_runner.score_for_panhard import FilterFn, timed_panhard_filter
from experiment_runner.timeout import SCORE_TIMEOUT_SECONDS
from panhard_filter import filter_paths

if TYPE_CHECKING:
    from matplotlib.figure import Figure


def run_coverage_with_filter_panhard(
    experiment: Experiment,
    root: Path,
    *,
    ranking: str,
    output_dir: Path,
    render: bool = True,
    run_set: RunSet = default_run_set,
    filter_fn: FilterFn = filter_paths,
    timeout: float = DESIGN_TIMEOUT_SECONDS,
    filter_timeout: float = SCORE_TIMEOUT_SECONDS,
) -> dict:
    results = {}
    for dataset in experiment.datasets:
        directory = dataset_dir(root, dataset)
        paths = [directory / name for name in list_basenames(directory)]
        print(f"{dataset} panhard-filter {ranking} dont-stop", flush=True)
        trace = timed_panhard_filter(paths, ranking, filter_fn=filter_fn, timeout=filter_timeout)
        if trace is None:
            print(f"{dataset} panhard-filter returned no trace", flush=True)
            results[dataset] = {"stop_count": None, "steps": None}
            continue

        steps = []
        with ExitStack() as stack:
            if run_set is default_run_set:
                scratch = Path(stack.enter_context(tempfile.TemporaryDirectory()))
                profiles = {
                    tool: prepare_profiles(tool, paths, scratch / tool, timeout)
                    for tool, _, _ in ANALYZERS
                }
            for index, step in enumerate(trace.steps):
                coverage = {}
                for tool, _, _ in ANALYZERS:
                    if run_set is default_run_set:
                        coverage[tool] = summarize_profiles(
                            tool, step.remaining, profiles[tool], scratch / "reports",
                        )
                    else:
                        profile_dir = output_dir / "profiles" / experiment.id / dataset / str(index) / tool
                        coverage[tool] = run_set(tool, step.remaining, profile_dir, timeout)
                steps.append({
                    "remaining_count": step.remaining_count,
                    "score": step.score,
                    "residual": step.residual,
                    "coverage": coverage,
                })

        results[dataset] = {"stop_count": trace.stop_count, "steps": steps}

    if not render:
        return results

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    output_dir.mkdir(parents=True, exist_ok=True)
    fig = plot_panhard_coverage(results, experiment)
    try:
        fig.savefig(output_dir / f"{experiment.id}.png", dpi=180)
        fig.savefig(output_dir / f"{experiment.id}.svg")
    finally:
        plt.close(fig)
    return results


def plot_panhard_coverage(results: dict, experiment: Experiment) -> Figure:
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator

    datasets = experiment.datasets
    fig = plt.figure(figsize=(12, 10 * len(datasets)), constrained_layout=True)
    grid = fig.add_gridspec(3 * len(datasets), 2)
    fig.suptitle(experiment.title)
    for index, dataset in enumerate(datasets):
        row = 3 * index
        diversity = fig.add_subplot(grid[row, :])
        diversity.set(title=dataset, ylabel="Diversity")
        panels = []
        for offset, (metric, title) in enumerate((("line", "Line"), ("mcdc", "MC/DC")), 1):
            for col, (tool, label, color) in enumerate(reversed(ANALYZERS)):
                ax = fig.add_subplot(grid[row + offset, col], sharex=diversity)
                ax.set(title=f"{label} · {title}", ylabel="Coverage (%)", xlabel="Files remaining")
                panels.append((ax, tool, color, metric))
        payload = results[dataset]
        steps = payload["steps"]
        if not steps:
            diversity.text(
                0.5, 0.5, "Panhard filter timeout or failure",
                ha="center", va="center", transform=diversity.transAxes,
            )
            continue

        counts = [step["remaining_count"] for step in steps]
        scores = [step["score"] for step in steps]
        diversity.plot(counts, scores, marker="o", color=tool_color("panhard-measure", 0),
                       label="Panhard diversity")
        peak = plot_residual(diversity, counts, [step["residual"] for step in steps], scores)
        for ax, tool, color, metric in panels:
            if peak is not None:
                ax.axvline(peak, color=RESIDUAL_COLOR, linewidth=4, label="Maximum Panhard + residual")
            ax.bar(counts, [step["coverage"][tool][metric] for step in steps], color=color)
        first = first_decrease_position(counts, scores)
        for axis in [diversity, *(ax for ax, *_ in panels)]:
            if first is not None:
                axis.axvline(first, color=tool_color("panhard-measure", 0), linestyle="--",
                             label="first panhard decrease")
            axis.grid(axis="y", alpha=0.3)
        diversity.legend(fontsize=8)
        diversity.set_xlim(max(counts) + 0.5, min(counts) - 0.5)
        diversity.xaxis.set_major_locator(MaxNLocator(nbins=8, integer=True))
    return format_matplotlib(fig)
