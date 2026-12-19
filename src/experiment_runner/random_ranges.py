"""Plotly envelopes over seeded one-file removal traces."""

from collections import defaultdict
from itertools import groupby
from statistics import median

import plotly.graph_objects as go

from .plotting import ADJUSTED_COLOR, ADJUSTED_LABEL, adjusted_scores
from .plotting import RESIDUAL_COLOR, first_decrease_position, peak_position
from .score_for_panhard import PANHARD


def envelope(runs, getter, label, color, *, percent=False, landmarks=(), dash=None):
    samples = defaultdict(list)
    for run in runs:
        for step in run["steps"]:
            values = samples[step["remaining_count"]]
            value = getter(step)
            if value is not None:
                values.append(value)
    traces = []
    counts = sorted(samples, reverse=True)
    for present, section in groupby(counts, key=lambda count: bool(samples[count])):
        section = list(section)
        if not present:
            continue
        x = [100 * n / counts[0] for n in section] if percent else section
        low = [min(samples[n]) for n in section]
        high = [max(samples[n]) for n in section]
        middle = [median(samples[n]) for n in section]
        customdata = list(zip(low, middle, high))
        text = []
        for n in section:
            events = [f"{name}: {len(positions)}/{len(runs)} runs"
                      for name, positions in landmarks if positions and min(positions) <= n <= max(positions)]
            text.append("<br>".join([f"{n} files", f"Contributing runs: {len(samples[n])}", *events]))
        for y, fill, width in ((low, None, 1), (high, "tonexty", 1), (middle, None, 3)):
            traces.append(go.Scatter(x=x, y=y, name=label, mode="lines+markers",
                                     line=dict(color=color, width=width, dash=dash), marker_size=3,
                                     text=text, customdata=customdata,
                                     hovertemplate=("%{text}<br>Min %{customdata[0]} · Median %{customdata[1]}"
                                                    " · Max %{customdata[2]}"),
                                     fill=fill))
    return traces


def score_ranges(runs, tools, colors):
    landmarks = defaultdict(list)
    adjusted = []
    for run in runs:
        steps = run["steps"]
        x = [step["remaining_count"] for step in steps]
        for tool in (PANHARD, "levassor-measure"):
            if not steps or tool not in steps[0]["measures"]:
                continue
            values = [step["measures"][tool]["value"] for step in steps]
            name = "first panhard decrease" if tool == PANHARD else "first levassor decrease"
            decrease = first_decrease_position(x, values)
            if decrease is not None:
                landmarks[name].append(decrease)
            if tool == PANHARD:
                residuals = [step["measures"][tool]["residual"] for step in steps]
                adjusted.append(dict(steps=[
                    dict(remaining_count=n, value=v)
                    for n, v in zip(x, adjusted_scores(values, residuals), strict=True)
                ]))
                peak = peak_position(x, residuals, values)
                if peak is not None:
                    landmarks["Maximum Panhard + residual"].append(peak)
    traces = []
    for tool in dict.fromkeys((PANHARD, *tools)):
        traces.extend(envelope(runs, lambda s: s["measures"][tool]["value"], tool, colors[tool],
                               landmarks=landmarks.items()))
    traces.extend(envelope(runs, lambda s: s["measures"][PANHARD]["residual"], "Residual",
                           RESIDUAL_COLOR, landmarks=landmarks.items(), dash="dash"))
    traces.extend(envelope(adjusted, lambda s: s["value"], ADJUSTED_LABEL,
                           ADJUSTED_COLOR, landmarks=landmarks.items(), dash="dash"))
    return traces, landmarks
