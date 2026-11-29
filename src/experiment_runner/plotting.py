from __future__ import annotations

COLORS = ("#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
          "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf")
MEASURE_COLORS = dict(zip(
    ("panhard-measure", "levassor-measure", "poisson-measure", "ncd1-measure"), COLORS
))


def tool_color(name: str, index: int) -> str:
    return MEASURE_COLORS.get(name, COLORS[index % len(COLORS)])


RESIDUAL_COLOR = "#9467bd"


def peak_position(positions, residuals):
    valid = (i for i, value in enumerate(residuals) if value is not None)
    peak = max(valid, key=residuals.__getitem__, default=None)
    return positions[peak] if peak is not None else None


def plot_residual(ax, positions, residuals):
    ax.plot(positions, residuals, color=RESIDUAL_COLOR, linestyle=":", marker=".",
            label="Residual")
    peak = peak_position(positions, residuals)
    if peak is not None:
        ax.axvline(peak, color=RESIDUAL_COLOR, linewidth=4, label="Maximum residual")
