"""Interactive figures assembled from the planned cells and their checkpoints."""

from collections import defaultdict
from pathlib import Path
from statistics import median

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .config import REPEATED_RANDOM_TYPES, REPEATED_SCORE_TYPES, TIMING_TYPE
from .measurements import TIMING_COLUMNS
from .coverage_with_filter_fast import BUDGET_PERCENTS, GOALS, PLOT_ROWS
from .plotting import ADJUSTED_COLOR, ADJUSTED_LABEL, adjusted_scores
from .plotting import FILTER_COLORS, RESIDUAL_COLOR, first_decrease_position, peak_position, tool_color
from .plot_numbers import ZOOM_TICKS, format_figure, numeric_ticks, plot_number
from .random_ranges import envelope, score_ranges
from .results import collect_cells, for_seed, merge_runs
from .score_for_fastr import BUDGET_PCTS
from .score_for_panhard import PANHARD


# Issue panels put the combined count first, followed by the analyzer columns.
ISSUE_COLUMNS = (PLOT_ROWS[-1], *PLOT_ROWS[:-1])
ISSUE_METRICS = (("total", "Total matches"), ("unique", "Distinct IDs"))


def _issue_tools(tool):
    return [t for t, _, _ in PLOT_ROWS[:-1]] if tool == "both" else [tool]


def _add_residual(panel, x, residuals, scores):
    panel.append(go.Scatter(x=x, y=residuals, name="Residual", mode="lines",
                            line=dict(color=RESIDUAL_COLOR, dash="dash")))
    panel.append(go.Scatter(x=x, y=adjusted_scores(scores, residuals), name=ADJUSTED_LABEL,
                            mode="lines", line=dict(color=ADJUSTED_COLOR, dash="dash")))
    return peak_position(x, residuals, scores)


def _coverage_box(values, category, analyzer, color):
    from matplotlib.cbook import boxplot_stats

    if not values:
        return go.Box(name=analyzer, marker_color=color, x=[], y=[])
    stats, = boxplot_stats(values, whis=(0, 100))
    return go.Box(name=analyzer, marker_color=color, x=[category], y=[values],
                  q1=[stats["q1"]], median=[stats["med"]], q3=[stats["q3"]],
                  lowerfence=[stats["whislo"]], upperfence=[stats["whishi"]],
                  mean=[stats["mean"]], boxmean=True)


def _timing_figure(exp, cells):
    datasets = [dataset for dataset in exp.datasets if any((dataset, tool) in cells for tool in TIMING_COLUMNS)]
    fast = [cells.get((dataset, "fast")) or {} for dataset in datasets]
    preparation = [row.get("preparation_seconds") for row in fast]
    selection = [row.get("filter_seconds") for row in fast]
    totals = [a + b if a is not None and b is not None else None
              for a, b in zip(preparation, selection, strict=True)]

    def labels(values):
        return [f"{plot_number(value, precision=3)} s" if value is not None else "" for value in values]

    fig = go.Figure()
    tools = {tool for _, tool in cells}
    missing = 0
    maximum = 0
    for tool in TIMING_COLUMNS:
        if tool not in tools:
            continue
        if tool == "fast":
            values = totals
            fig.add_bar(name="FAST · coverage and preparation", x=datasets, y=preparation, offsetgroup=tool)
            fig.add_bar(name="FAST · filtering", x=datasets, y=selection, offsetgroup=tool,
                        marker_color=FILTER_COLORS["adequate"],
                        text=labels(totals), textposition="outside", cliponaxis=False)
        else:
            values = [(cells.get((dataset, tool)) or {}).get("panhard_seconds") for dataset in datasets]
            ranking = exp.options["ranking"]
            color = FILTER_COLORS[ranking] if tool == "panhard" else tool_color(tool, 0)
            fig.add_bar(name=f"{tool}-{ranking}", x=datasets, y=values, marker_color=color,
                        offsetgroup=tool, text=labels(values), textposition="outside", cliponaxis=False)
        for dataset, value in zip(datasets, values, strict=True):
            if value is not None:
                maximum = max(maximum, value)
            elif (dataset, tool) in cells:
                missing += 1
    title = exp.title + (f" ({missing} missing)" if missing else "")
    fig.update_layout(title=title, barmode="stack", yaxis_title="Elapsed time (seconds)",
                      xaxis_title="Dataset", legend=dict(orientation="h", y=-0.3))
    numeric_ticks(fig.layout.yaxis, [0, maximum or 1])
    return format_figure(fig)


def _fit_menu(fig, row, col, axis, limits, scale):
    return dict(
        type="buttons", direction="right", showactive=True, active=1,
        x=fig.get_subplot(row, col).xaxis.domain[1], xanchor="right", y=fig.layout[axis].domain[1], yanchor="bottom",
        pad=dict(b=24),
        buttons=[
            dict(label="Fit to data", method="relayout", args=[{axis + ".range": limits}]),
            dict(label="Fit to scale", method="relayout", args=[{axis + ".range": scale}]),
        ],
    )


def _mutation_heatmap(fig, data):
    from .mutation_pipeline import OUTCOMES

    designs, outcomes = data["designs"], data["outcomes"]
    counts = [len(row) - row.count("Unchanged") for row in outcomes]
    rows = sorted(range(len(counts)), key=lambda i: -counts[i])
    totals = [len(col) - col.count("Unchanged") for col in zip(*outcomes, strict=True)]
    cols = sorted(range(len(designs)), key=lambda j: -totals[j])
    detected = data["detected"][0][0]
    labels = [f"M{i} · {counts[i]}" for i in rows]
    mutants = [f"M{i} · {data['sampled'][i]}<br>{counts[i]} of {len(designs)} files" for i in rows]
    files = [designs[j] for j in cols]
    colors = ("#e6edf5", "#087f83", "#bf3655", "#e59619", "#7554a4")
    scale = [[edge / len(colors), color] for i, color in enumerate(colors) for edge in (i, i + 1)]
    text = [[outcomes[i][j] for j in cols] for i in rows]
    top = fig.layout.yaxis3.domain[1]
    fig.add_trace(go.Heatmap(
        x=files, y=mutants, text=text, z=[[OUTCOMES.index(v) for v in row] for row in text],
        zmin=-0.5, zmax=len(colors)-0.5, colorscale=scale, zsmooth=False,
        colorbar=dict(orientation="h", x=0, xanchor="left", y=top, yanchor="bottom",
                      len=0.65, thickness=12, outlinewidth=0, tickvals=list(range(len(colors))),
                      ticktext=OUTCOMES),
        hovertemplate="<b>%{text}</b><br>%{y}<br>%{x}<extra></extra>",
    ), row=3, col=1)
    fig.add_annotation(text="<b>Mutant detection by file</b>", showarrow=False,
                       xref="paper", yref="paper", x=0, xanchor="left", y=top, yshift=68)
    fig.update_xaxes(row=3, col=1, type="category", tickvals=files[::10],
                     ticktext=list(range(1, len(files) + 1, 10)),
                     title_text="File rank by number of mutants detected")

    def view(n):
        stride = (n + 44) // 45
        return dict(range=[n - 0.5, -0.5], tickvals=mutants[::stride], ticktext=labels[::stride])

    fig.update_yaxes(row=3, col=1, type="category", **view(detected or len(rows)),
                     title_text="Mutant · detecting files")
    if 0 < detected < len(rows):
        return dict(type="buttons", direction="right", active=0, x=1, xanchor="right",
                    y=top, yanchor="bottom", pad=dict(b=16), buttons=[
                        dict(label=f"{label} ({n})", method="relayout",
                             args=[{f"yaxis3.{k}": v for k, v in view(n).items()}])
                        for label, n in (("Detected", detected), ("All", len(rows)))
                    ])


def _mutation_figure(exp, cells):
    from .mutation_filters import FILTERS
    from .mutation_pipeline import SAMPLE_SIZE

    data = cells.get((exp.datasets[0], "mutations"))
    if data is None:
        raise ValueError(f"{exp.id}: missing mutation result")
    heatmap = "outcomes" in data
    fig = make_subplots(rows=3 if heatmap else 2, cols=1, shared_xaxes=False,
                        row_heights=[1, 1, 2.8] if heatmap else None,
                        vertical_spacing=0.09 if heatmap else 0.16)
    fig.update_xaxes(row=1, col=1, matches="x2", showticklabels=False)
    menus = []
    for row, (key, title, upper) in enumerate((
        ("files", "Files retained", data["files"][0][0]),
        ("detected", "Mutants detected", SAMPLE_SIZE),
    ), 1):
        for name, label, values in zip(("original", *FILTERS), data["labels"], data[key], strict=True):
            box = _coverage_box(values, label, label, FILTER_COLORS[name])
            fig.add_trace(box, row=row, col=1)
        counts = [count for group in data[key] for count in group]
        lo, hi = min(counts), max(counts)
        pad = max(0.5, (hi - lo) * 0.05)
        scale = [0, upper]
        axis = "yaxis" if row == 1 else "yaxis2"
        menus.append(_fit_menu(fig, row, 1, axis, [lo - pad, hi + pad], scale))
        fig.update_yaxes(row=row, col=1, title_text=title, range=scale,
                         dtick=max(1, upper // 5))
    if heatmap:
        menu = _mutation_heatmap(fig, data)
        if menu:
            menus.append(menu)
    fig.update_layout(title=exp.title, showlegend=False, height=1740 if heatmap else 800, updatemenus=menus,
                      margin=dict(t=130), title_y=1, title_yanchor="top", title_pad_t=8)
    return format_figure(fig)


def build_figure(exp, cells):
    if exp.type == "mutations":
        return _mutation_figure(exp, cells)
    if exp.type == TIMING_TYPE:
        return _timing_figure(exp, cells)
    panels = defaultdict(list)
    decreases = {}
    stops = {}
    peaks = {}
    shared = {}
    missing = partial = 0
    tools = dict.fromkeys((*exp.tools, PANHARD))
    colors = {tool: tool_color(tool, i) for i, tool in enumerate(tools)}
    processed = set()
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
                for tool in exp.tools
            ]
            if failed:
                missing += int(all(failed))
                partial += int(any(failed) and not all(failed))
            for scorer in exp.tools:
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
        elif exp.type == "issues_after_filter_fast":
            from .issues_after_filter_fast import SETS

            for metric, title in (*ISSUE_METRICS, ("files", "Files retained (%)")):
                for tool, label, color in ISSUE_COLUMNS:
                    if metric == "files" and tool == "both":
                        continue
                    issue_tools = _issue_tools(tool)
                    draws = list(zip(*(data.get(t, []) for t in issue_tools), strict=True))
                    upper = 100 if metric == "files" else max(
                        (sum(d["Original"][metric] for d in group) for group in draws), default=1
                    )
                    panel = panels[f"{dataset} · {label} · {title}", title, max(1, upper)]
                    for category in SETS:
                        if metric == "files":
                            values = [100 * draw[category]["files"] / draw["Original"]["files"]
                                      for (draw,) in draws if category in draw and draw["Original"]["files"]]
                        else:
                            values = [sum(d[category][metric] for d in group) for group in draws
                                      if all(category in d for d in group)]
                        panel.append(_coverage_box(values, category, label, color))
        elif exp.type in REPEATED_RANDOM_TYPES and not (
            exp.type == "score_for_panhard" and "steps" in data and "seed" not in data
        ):
            if dataset in processed:
                continue
            processed.add(dataset)
            runs = merge_runs(*(v for (d, _), v in cells.items() if d == dataset))["runs"]
            partial += int(bool(runs) and (len(runs) < 10 or any(
                measure["value"] is None or ("residual" in measure and measure["residual"] is None)
                for run in runs for step in run["steps"] for measure in step.get("measures", {}).values()
            )))
            if exp.type in REPEATED_SCORE_TYPES:
                key = dataset, "Score", 1
                panels[key], marks = score_ranges(runs, exp.tools, colors)
                for name, markers in (("first panhard decrease", stops), ("first levassor decrease", decreases),
                                      ("Maximum Panhard + residual", peaks)):
                    if marks[name]:
                        markers[key] = marks[name]
            else:
                for metric, title in ISSUE_METRICS:
                    for tool, label, color in ISSUE_COLUMNS:
                        def count(step):
                            return sum(step["issues"][t][metric] for t in _issue_tools(tool))
                        traces = envelope(runs, count, label, color, percent=True)
                        upper = max(_values(traces), default=1)
                        panels[f"{dataset} · {label} · {title}", title, max(1, upper)] = traces
        elif exp.type == "issues_after_filter_panhard":
            steps = data.get("steps") or []
            missing += int(payload is not None and not steps)
            x = [100 * step["remaining_count"] / steps[0]["remaining_count"] for step in steps]
            scores = [step["score"] for step in steps]
            stop_pct = first_decrease_position(x, scores)
            key = (f"{dataset} · Panhard diversity", "Diversity", 1)
            panels[key].append(go.Scatter(x=x, y=scores, name="Panhard", line_color=colors[PANHARD]))
            peak = _add_residual(panels[key], x, [step["residual"] for step in steps], scores)
            peaks[key] = peak
            stops[key] = stop_pct
            for metric, title in ISSUE_METRICS:
                for tool, label, color in ISSUE_COLUMNS:
                    issue_tools = _issue_tools(tool)
                    values = [sum(step["issues"][t][metric] for t in issue_tools) for step in steps]
                    key = (f"{dataset} · {label} · {title}", title, max([1, *values]))
                    panels[key].append(go.Scatter(x=x, y=values, name=label, line_color=color))
                    peaks[key] = peak
                    stops[key] = stop_pct
        elif exp.type == "coverage_with_filter_fast":
            if exp.parallelize and column == "coverage":
                from .coverage_with_filter_fast import FILTER_DRAWS

                missing += FILTER_DRAWS if payload is None else data.get("missing_jobs", 0)
            for metric, title in GOALS[:2]:
                for analyzer, label, color in PLOT_ROWS[:-1]:
                    budgets = data.get("budgets", {}).get(analyzer, {})
                    panel = panels[f"{dataset} · {label} · {title}", "Coverage (%)", 100]
                    for pct in BUDGET_PERCENTS:
                        values = [draw[metric] for draw in budgets.get(str(pct), [])]
                        panel.append(_coverage_box(values, f"{pct}%", label, color))
            for analyzer, label, color in PLOT_ROWS:
                panel = panels[f"{dataset} · {label} · Adequacy", "Files kept (%)", 100]
                for metric, goal in GOALS:
                    counts = data.get("adequacy", {}).get(analyzer, {}).get(metric, [])
                    values = [100 * n / data["dataset_size"] for n in counts if data.get("dataset_size")]
                    panel.append(_coverage_box(values, goal, label, color))
        elif exp.type.startswith("coverage_"):
            steps = data.get("steps") or []
            missing += int(payload is not None and not steps)
            x = [s["remaining_count"] for s in steps]
            if exp.type == "coverage_with_filter_panhard":
                key = (f"{dataset} · Panhard diversity", "Panhard diversity", 1)
                panels[key].append(
                    go.Scatter(
                        x=x,
                        y=[s["score"] for s in steps],
                        name="Panhard",
                        line_color=colors[PANHARD],
                    )
                )
                stop = stops[key] = first_decrease_position(x, [s["score"] for s in steps])
                peak = peaks[key] = _add_residual(panels[key], x, [s["residual"] for s in steps],
                                           [s["score"] for s in steps])
            for metric in ("line", "mcdc"):
                for analyzer, label, color in PLOT_ROWS:
                    if analyzer != "both":
                        title = "Line" if metric == "line" else "MC/DC"
                        key = (f"{dataset} · {label} · {title}", "Coverage (%)", 100)
                        if exp.type == "coverage_with_filter_panhard":
                            stops[key] = stop
                            peaks[key] = peak
                        panels[key].append(
                            go.Bar(
                                x=x,
                                y=[s["coverage"][analyzer][metric] for s in steps],
                                name=label, marker_color=color,
                            )
                        )
        else:
            random = exp.type == "score_for_random_filter"
            base = exp.tools[0] if random else PANHARD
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
                        if tool == "levassor-measure":
                            decreases[key] = first_decrease_position(x, [m["value"] for m in measures])
                        if tool == PANHARD:
                            peaks[key] = _add_residual(panel, x, [m["residual"] for m in measures],
                                                       [m["value"] for m in measures])
                            stops[key] = first_decrease_position(x, [m["value"] for m in measures])
            for tool, counts in groups.items():
                xs, ys = [], []
                for (count, pct), scores in sorted(counts.items(), reverse=True):
                    xs.extend([f"{pct:.1f}% · {count} · n={len(scores)}"] * len(scores))
                    ys.extend(scores)
                panel.append(go.Box(x=xs, y=ys, name=tool, marker_color=colors[tool]))

    return format_figure(_layout(exp, panels, stops, peaks, decreases, missing, partial))


def _values(traces):
    for trace in traces:
        for item in trace.y or ():
            if isinstance(item, (tuple, list)):
                yield from item
            elif item is not None:
                yield item


def _layout(exp, panels, stops, peaks, decreases, missing, partial):
    if exp.type == "coverage_with_filter_fast":
        block = [[{}, {}, None], [{}, {}, None], [{}, {}, {}]]
    elif exp.type == "issues_after_filter_fast":
        block = [[{}, {}, {}], [{}, {}, {}], [None, {}, {}]]
    elif exp.type.startswith("issues_after_filter_panhard"):
        block = [[{"colspan": 3}, None, None], [{}, {}, {}], [{}, {}, {}]]
    elif exp.type == "issues_after_filter_pure_random":
        block = [[{}, {}, {}], [{}, {}, {}]]
    elif exp.type == "coverage_with_filter_pure_random":
        block = [[{}, {}], [{}, {}]]
    elif exp.type == "coverage_with_filter_panhard":
        block = [[{"colspan": 2}, None], [{}, {}], [{}, {}]]
    else:
        block = [[{}]]
    per_dataset = sum(cell is not None for row in block for cell in row)
    specs = block * (len(panels) // per_dataset)
    rows, cols = len(specs), len(block[0])
    positions = [(r, c) for r, cells in enumerate(specs, 1)
                 for c, cell in enumerate(cells, 1) if cell is not None]
    categories = exp.type in ("score_per_measure", "measure_per_set", "score_for_random_filter")
    longest = max((len(str(x)) for traces in panels.values() for trace in traces
                   for x in (trace.x or ())), default=0) if categories else 0
    # At 45 degrees a 12px tick label needs about six vertical pixels per character.
    label_space = longest * 6
    gap = 128 + label_space
    inner_height = rows * 260 + (rows - 1) * gap
    bottom = 65 + label_space
    titles = [key[0].split(" · ", 1)[1] if cols > 1 else key[0] for key in panels]
    fig = make_subplots(
        rows=rows, cols=cols, specs=specs, subplot_titles=titles,
        vertical_spacing=gap / inner_height if rows > 1 else 0,
    )
    menus = []
    marker_legend = set()
    trace_legend = set()
    for index, ((row, col), (key, traces)) in enumerate(zip(positions, panels.items(), strict=True), 1):
        _, unit, upper = key
        if cols > 1 and (index - 1) % per_dataset == 0:
            fig.add_annotation(text=key[0].split(" · ", 1)[0], showarrow=False,
                               xref="paper", yref="paper", x=0.5,
                               y=fig.get_subplot(row, col).yaxis.domain[1], yshift=68)

        for trace in traces:
            trace.update(legendgroup=trace.name, showlegend=trace.name not in trace_legend)
            trace_legend.add(trace.name)
            fig.add_trace(trace, row=row, col=col)
        fig.update_yaxes(title_text=unit, row=row, col=col)
        if exp.type == "score_for_fastr":
            xlabel = "Budget (% of original suite)"
        elif exp.type == "score_for_random_filter":
            xlabel = "Remaining files (% · count · sample size)"
        elif exp.type.endswith("_pure_random") or exp.type.startswith(("score_for_panhard", "coverage_with_filter_panhard", "issues_after_filter_panhard")):
            xlabel = "Remaining file count"
            if exp.type.startswith("issues_after_filter_"):
                xlabel = "Remaining files (% of initial set)"
                fig.update_xaxes(ticksuffix="%", row=row, col=col)
            fig.update_xaxes(autorange="reversed", row=row, col=col)
            xs = [x for trace in traces for x in trace.x if isinstance(x, (int, float))]
            if xs:
                numeric_ticks(fig.get_subplot(row, col).xaxis, [min(xs), max(xs)])
        else:
            xlabel = {"score_per_measure": "Dataset", "measure_per_set": "Measure"}.get(
                exp.type
            )
        if categories:
            fig.update_xaxes(tickangle=-45, row=row, col=col)
        fig.update_xaxes(title_text=xlabel, automargin=True, row=row, col=col)
        for name, position, color, dash, width in (
            ("Maximum Panhard + residual", peaks.get(key), RESIDUAL_COLOR, "solid", 4),
            ("first levassor decrease", decreases.get(key), tool_color("levassor-measure", 0), "dash", 2),
            ("first panhard decrease", stops.get(key), tool_color(PANHARD, 0), "dash", 2),
        ):
            if position is not None:
                if isinstance(position, list):
                    lo, hi = min(position), max(position)
                    if lo != hi:
                        fig.add_vrect(x0=lo, x1=hi, name=name, legendgroup=name, layer="below",
                                      line_width=0, fillcolor=color, opacity=0.16,
                                      showlegend=name not in marker_legend, row=row, col=col)
                        marker_legend.add(name)
                    position = median(position)
                fig.add_vline(x=position, name=name, legendgroup=name,
                              showlegend=name not in marker_legend,
                              line=dict(color=color, dash=dash, width=width), row=row, col=col)
                marker_legend.add(name)
        axis = "yaxis" + (str(index) if index > 1 else "")
        values = list(_values(traces))
        limits = [0, upper]
        if values:
            lo, hi = min(values), max(values)
            pad = max((hi - lo) * 0.05, upper * 0.001)
            if exp.type == "issues_after_filter_fast":
                pad = max(0.5, pad)
                if upper <= 10 and hi - lo < 6:
                    fig.update_yaxes(dtick=1, row=row, col=col)
            limits = [lo - pad, hi + pad]
        scale = [0, upper]
        if values and any(trace.name == "Residual" for trace in traces):
            # Residuals can be negative and the adjusted score can exceed one.
            scale = [min(0, lo), max(upper, hi)]
        fig.update_yaxes(range=scale, row=row, col=col)
        menus.append(_fit_menu(fig, row, col, axis, limits, scale))
    title = f"{exp.title} · {missing} missing executions"
    if partial:
        title += f" · {partial} partial executions"
    fig.update_layout(
        title=title,
        margin=dict(t=130, b=bottom),
        title_y=1, title_yanchor="top", title_pad_t=8,
        boxmode="overlay" if exp.type in ("coverage_with_filter_fast", "issues_after_filter_fast") else "group",
        barmode="overlay" if exp.type in ("score_per_measure", "measure_per_set") else "group",
        height=inner_height + 130 + bottom,
        showlegend=exp.type != "score_per_measure",
        updatemenus=menus,
    )
    return fig


def render_job_preview(experiment, job, results_dir: Path):
    results = collect_cells(experiment, results_dir, job=job)
    if job is None:
        preview_id, assigned = experiment.id, results
    else:
        preview_id = job.id
        assigned = {cell: for_seed(results[cell], job.seed) for cell in job.cells()}
    build_figure(experiment, assigned).write_html(
        results_dir / f"{preview_id}.html", include_plotlyjs=True, post_script=ZOOM_TICKS, auto_open=False
    )


def render(experiment, results_dir: Path, output_dir: Path, *, batch_ids=None):
    cells = collect_cells(experiment, results_dir, batch_ids=batch_ids)
    output_dir.mkdir(parents=True, exist_ok=True)
    figure = build_figure(experiment, cells)
    figure.write_html(
        output_dir / f"{experiment.id}.html",
        include_plotlyjs="directory", post_script=ZOOM_TICKS,
        auto_open=False,
    )
    preview = output_dir / f"{experiment.id}.svg"
    if next(_values(figure.data), None) is not None:
        # to_image finishes the browser export before replacing an existing preview.
        width = 1200 if experiment.type.startswith(("coverage_", "issues_after_filter_", "mutations")) else None
        preview.write_bytes(figure.to_image(format="svg", width=width))
    else:
        preview.unlink(missing_ok=True)
