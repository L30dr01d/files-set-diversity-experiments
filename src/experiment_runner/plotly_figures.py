"""Interactive figures assembled from the planned cells and their checkpoints."""

from collections import defaultdict
from pathlib import Path

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .coverage_with_filter import COLUMNS, PLOT_ROWS
from .plotting import RESIDUAL_COLOR, peak_position, tool_color
from .results import collect_cells
from .score_for_fastr import BUDGET_PCTS
from .score_for_panhard import PANHARD


def _add_residual(panel, x, residuals):
    panel.append(go.Scatter(x=x, y=residuals, name="Residual", mode="lines+markers",
                            line=dict(color=RESIDUAL_COLOR, dash="dot")))
    return peak_position(x, residuals)


def build_figure(exp, cells):
    panels = defaultdict(list)
    stops = {}
    peaks = {}
    shared = {}
    missing = partial = 0
    tools = dict.fromkeys((*exp.tools, *exp.scorers, exp.filter_tool or PANHARD, PANHARD))
    colors = {tool: tool_color(tool, i) for i, tool in enumerate(tools)}
    for (dataset, column), payload in cells.items():
        data = payload or {}
        missing += int(payload is None or ("value" in data and data["value"] is None))
        if exp.type in ("score_per_measure", "measure_per_set"):
            by_tool = exp.type == "score_per_measure"
            title, category = (column, dataset) if by_tool else (dataset, column)
            trace = go.Bar(marker_color=colors[column])
            if by_tool and data.get("value") == 0:
                trace.update(text="0", textposition="outside", cliponaxis=False)
            trace.update(
                x=[category],
                y=[data.get("value")],
                name=category,
                customdata=[[data.get("seconds"), data.get("peak_memory_mib")]],
                hovertemplate="%{x}<br>Score %{y}<br>Seconds %{customdata[0]}<br>MiB %{customdata[1]}<extra></extra>",
            )
            panels[title, "Score", 1].append(trace)
        elif exp.type == "score_for_fastr":
            failed = [
                entry["measures"][tool]["value"] is None
                for entry in data.values()
                for tool in exp.scorers
            ]
            if failed:
                missing += int(all(failed))
                partial += int(any(failed) and not all(failed))
            for scorer in exp.scorers:
                ys = [
                    (data.get(str(p), {}).get("measures", {}).get(scorer) or {}).get(
                        "value"
                    )
                    for p in BUDGET_PCTS
                ]
                panels[f"{dataset} · {column}", "Score", 1].append(
                    go.Scatter(
                        x=[f"{p}%" for p in BUDGET_PCTS],
                        y=ys,
                        name=scorer,
                        line_color=colors[scorer],
                        mode="lines+markers",
                    )
                )
        elif exp.type == "coverage_with_filter":
            for analyzer, label, _ in PLOT_ROWS:
                for metric, title, adequate in COLUMNS:
                    if analyzer == "both" and not adequate:
                        continue
                    unit = "Files kept (%)" if adequate else "Coverage (%)"
                    panel = panels[f"{dataset} · {label} · {title}", unit, 100]
                    if adequate:
                        counts = (
                            data.get("adequacy", {}).get(analyzer, {}).get(metric, [])
                        )
                        panel.append(
                            go.Box(
                                y=[
                                    100 * n / data["dataset_size"]
                                    for n in counts
                                    if data["dataset_size"]
                                ],
                                name=label,
                            )
                        )
                    else:
                        for budget, draws in (
                            data.get("budgets", {}).get(analyzer, {}).items()
                        ):
                            panel.append(
                                go.Box(
                                    y=[draw[metric] for draw in draws],
                                    name=f"{budget}%",
                                )
                            )
        elif exp.type.startswith("coverage_"):
            steps = data.get("steps") or []
            missing += int(payload is not None and not steps)
            x = [s["remaining_count"] for s in steps]
            key = (dataset, "Panhard diversity", 1)
            panels[key].append(
                go.Scatter(
                    x=x,
                    y=[s["score"] for s in steps],
                    name="Panhard",
                    line_color=colors[PANHARD],
                )
            )
            stops[key] = data.get("stop_count")
            peaks[key] = _add_residual(panels[key], x, [s["residual"] for s in steps])
            for metric in ("line", "mcdc"):
                key = (dataset, f"{metric.upper()} coverage (%)", 100)
                stops[key] = data.get("stop_count")
                for analyzer, label, color in PLOT_ROWS:
                    if analyzer != "both":
                        panels[key].append(
                            go.Bar(
                                x=x,
                                y=[s["coverage"][analyzer][metric] for s in steps],
                                name=label, marker_color=color,
                            )
                        )
        else:
            random = exp.type == "score_for_random_filter"
            base = (exp.filter_tool or exp.tools[0]) if random else PANHARD
            key = (dataset, "Score", 1)
            panel = panels[key]
            groups = defaultdict(lambda: defaultdict(list))
            runs = data.get("runs", []) if random else [data]
            if payload:
                failed = [
                    not run.get("steps") or step["measures"][column]["value"] is None
                    for run in runs
                    for step in (run.get("steps") or [None])
                ]
                missing += int(not failed or all(failed))
                partial += int(bool(failed) and any(failed) and not all(failed))
            for run in runs:
                steps = run.get("steps") or []
                if not steps:
                    continue
                seed = run.get("seed")
                identity = (dataset, seed)
                signature = (
                    data.get("stop_count"),
                    [
                        (
                            s["remaining_count"],
                            s.get("subset_digest"),
                            s["measures"][base]["value"],
                            s["measures"][base].get("residual"),
                        )
                        for s in steps
                    ],
                )
                repeated = identity in shared
                if repeated and shared[identity] != signature:
                    raise ValueError(f"inconsistent shared trace {identity}")
                shared[identity] = signature
                tools = tuple(dict.fromkeys((base, column)))
                for tool in tools:
                    if tool == base and repeated:
                        continue
                    if random:
                        seen_counts = set()
                        for step in steps:
                            count = step["remaining_count"]
                            if count not in seen_counts:
                                groups[tool][count, step["remaining_pct"]].append(
                                    step["measures"][tool]["value"]
                                )
                                seen_counts.add(count)
                    else:
                        measures = [s["measures"][tool] for s in steps]
                        x = [s["remaining_count"] for s in steps]
                        panel.append(
                            go.Scatter(
                                x=x,
                                y=[m["value"] for m in measures],
                                name=tool,
                                line_color=colors[tool],
                                mode="lines+markers",
                            )
                        )
                        if tool == PANHARD:
                            peaks[key] = _add_residual(panel, x, [m["residual"] for m in measures])
                if not random:
                    stops[key] = data["stop_count"]
            for tool, counts in groups.items():
                xs, ys = [], []
                for (count, pct), scores in sorted(counts.items(), reverse=True):
                    xs.extend([f"{pct:.1f}% · {count} · n={len(scores)}"] * len(scores))
                    ys.extend(scores)
                panel.append(go.Box(x=xs, y=ys, name=tool, marker_color=colors[tool]))

    return _layout(exp, panels, stops, peaks, missing, partial)


def _layout(exp, panels, stops, peaks, missing, partial):
    rows = len(panels)
    categories = exp.type in ("score_per_measure", "measure_per_set", "score_for_random_filter")
    longest = max((len(str(x)) for traces in panels.values() for trace in traces
                   for x in (trace.x or ())), default=0) if categories else 0
    # At 45 degrees a 12px tick label needs about six vertical pixels per character.
    label_space = longest * 6
    gap = 128 + label_space
    inner_height = rows * 260 + (rows - 1) * gap
    bottom = 65 + label_space
    fig = make_subplots(
        rows=rows, cols=1, subplot_titles=[p[0] for p in panels],
        vertical_spacing=gap / inner_height if rows > 1 else 0,
    )
    menus = []
    marker_legend = set()
    trace_legend = set()
    for row, (key, traces) in enumerate(panels.items(), 1):
        _, unit, upper = key
        for trace in traces:
            trace.update(legendgroup=trace.name, showlegend=trace.name not in trace_legend)
            trace_legend.add(trace.name)
            fig.add_trace(trace, row=row, col=1)
        fig.update_yaxes(title_text=unit, row=row, col=1)
        if exp.type == "score_for_fastr":
            xlabel = "Budget (% of original suite)"
        elif exp.type == "score_for_random_filter":
            xlabel = "Remaining files (% · count · sample size)"
        elif exp.type.startswith(("score_for_panhard", "coverage_with_filter_panhard")):
            xlabel = "Remaining file count"
            fig.update_xaxes(autorange="reversed", row=row, col=1)
        else:
            xlabel = {"score_per_measure": "Dataset", "measure_per_set": "Measure"}.get(
                exp.type
            )
        if categories:
            fig.update_xaxes(tickangle=-45, row=row, col=1)
        fig.update_xaxes(title_text=xlabel, automargin=True, row=row, col=1)
        for name, position, color, dash, width in (
            ("Maximum residual", peaks.get(key), RESIDUAL_COLOR, "solid", 4),
            ("Filter stop", stops.get(key), "#333333", "dash", 2),
        ):
            if position is not None:
                fig.add_vline(x=position, name=name, legendgroup=name,
                              showlegend=name not in marker_legend,
                              line=dict(color=color, dash=dash, width=width), row=row, col=1)
                marker_legend.add(name)
        axis = "yaxis" + (str(row) if row > 1 else "")
        values = [v for trace in traces for v in (trace.y or ()) if v is not None]
        limits = [0, upper]
        if values:
            lo, hi = min(values), max(values)
            pad = max((hi - lo) * 0.05, upper * 0.001)
            limits = [lo - pad, hi + pad]
        fig.update_yaxes(range=limits, row=row, col=1)
        menus.append(dict(
            type="buttons", direction="right", showactive=False,
            x=1, xanchor="right", y=fig.layout[axis].domain[1], yanchor="bottom",
            pad=dict(b=24),
            buttons=[
                dict(label="Fit to data", method="relayout", args=[{axis + ".range": limits}]),
                dict(label="Full range", method="relayout", args=[{axis + ".range": [0, upper]}]),
            ],
        ))
    title = f"{exp.title} · {missing} missing executions"
    if partial:
        title += f" · {partial} partial executions"
    fig.update_layout(
        title=title,
        margin=dict(t=130, b=bottom),
        title_y=1, title_yanchor="top", title_pad_t=8,
        boxmode="group",
        barmode="overlay" if exp.type in ("score_per_measure", "measure_per_set") else "group",
        height=inner_height + 130 + bottom,
        showlegend=exp.type != "score_per_measure",
        updatemenus=menus,
    )
    return fig


def render_job_preview(experiment, index: int, results_dir: Path, job_id: str):
    results = collect_cells(experiment, results_dir)
    assigned = {cell: results[cell] for cell in experiment.clusters[index].cells()}
    build_figure(experiment, assigned).write_html(
        results_dir / f"{job_id}.html", include_plotlyjs=True, auto_open=False
    )


def render(experiment, results_dir: Path, output_dir: Path):
    cells = collect_cells(experiment, results_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    figure = build_figure(experiment, cells)
    figure.write_html(
        output_dir / f"{experiment.id}.html",
        include_plotlyjs="directory",
        auto_open=False,
    )
    preview = output_dir / f"{experiment.id}.svg"
    if any(y is not None for trace in figure.data for y in (trace.y or ())):
        # to_image finishes the browser export before replacing an existing preview.
        preview.write_bytes(figure.to_image(format="svg"))
    else:
        preview.unlink(missing_ok=True)
