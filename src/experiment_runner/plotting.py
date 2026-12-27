from __future__ import annotations

COLORS = ("#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
          "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf")
# Preserve the RNI and FAST selection colors from the timing comparison.
FILTER_COLORS = {
    "original": COLORS[7],
    "dpi": COLORS[9],
    "rni": "#636efa",
    "random": COLORS[3],
    "fast": COLORS[1],
    "adequate": "#00cc96",
}
MEASURE_COLORS = {
    "panhard-measure": COLORS[0],
    "panhard-optimized": COLORS[4],
    "levassor-measure": COLORS[1],
    "poisson-measure": COLORS[2],
    "ncd1-measure": COLORS[3],
    "levassor-v4": COLORS[6],
}


def tool_color(name: str, index: int) -> str:
    return MEASURE_COLORS.get(name, COLORS[index % len(COLORS)])


RESIDUAL_COLOR = "#9467bd"
ADJUSTED_COLOR = COLORS[5]
ADJUSTED_LABEL = "Panhard + residual − initial residual"


def adjusted_scores(scores, residuals):
    initial = residuals[0] if residuals else None
    return [
        score + (residual - initial) if None not in (score, residual, initial) else None
        for score, residual in zip(scores, residuals, strict=True)
    ]


def first_decrease_position(positions, values):
    previous = None
    for position, value in zip(positions, values, strict=True):
        if previous is not None and value is not None and value < previous:
            return position
        previous = value
    return None


def peak_position(positions, residuals, scores):
    pairs = zip(residuals, scores, strict=True)
    valid = ((i, r + s) for i, (r, s) in enumerate(pairs) if r is not None and s is not None)
    peak, _ = max(valid, key=lambda pair: pair[1], default=(None, None))
    return positions[peak] if peak is not None else None


def plot_residual(ax, positions, residuals, scores):
    ax.plot(positions, residuals, color=RESIDUAL_COLOR, linestyle="--",
            label="Residual")
    ax.plot(positions, adjusted_scores(scores, residuals), color=ADJUSTED_COLOR,
            linestyle="--", label=ADJUSTED_LABEL)
    peak = peak_position(positions, residuals, scores)
    if peak is not None:
        ax.axvline(peak, color=RESIDUAL_COLOR, linewidth=4, label="Maximum Panhard + residual")
    return peak
