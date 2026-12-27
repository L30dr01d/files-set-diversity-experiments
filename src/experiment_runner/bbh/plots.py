"""Visual conventions from Table I and Figures 2–4 of Yoon et al."""

from pathlib import Path

import numpy as np

COLORS = dict(
    tsdm="#1f77b4", ncd="#ff7f0e", word_2gram="#2ca02c", sbert="#d62728", random="#9467bd"
)
LABELS = dict(
    zip(COLORS, ["TSDm_ncd_multiset", "ART_ncd", "ART_word_2gram", "ART_sbert", "random"])
)


def save(fig, path: Path, caption):
    from matplotlib import pyplot as plt

    fig.text(0.5, 0.01, caption, ha="center", fontsize=9, family="serif")
    fig.tight_layout(rect=(0, 0.055, 1, 1))
    for ext in ("png", "pdf"):
        fig.savefig(path.with_suffix("." + ext), dpi=180)
    plt.close(fig)


def table(ax, values, paper):
    ax.set(xlim=(0, 10), ylim=(-0.5, 29))
    ax.axis("off")

    def text(x, y, s, bold=False, ha="center"):
        ax.text(
            x,
            y,
            s,
            fontfamily="serif",
            fontsize=12,
            ha=ha,
            va="center",
            weight="bold" if bold else "normal",
        )

    ax.hlines([28.9, 27.6, 26.4, 0], 0, 10, color="black", linewidth=[1.2, 0.8, 0.8, 1.2])
    ax.vlines([1, 3.7], 0, 28.9, color="black", lw=0.7)
    text(6.85, 28.25, "APFD")
    text(0.5, 27, "SRC")
    text(1.2, 27, "Task", ha="left")
    text(0.5, 13, "BBH", True)
    xs = np.linspace(4.35, 9.35, 5)
    for x, label in zip(xs, ["TSDm", "NCD", "2gram", "sBERT", "random"]):
        text(x, 27, label)
    for i, (name, row) in enumerate(values.items()):
        text(1.2, 25.6 - i, paper[name]["label"], ha="left")
        best = max((x for x in row.values() if x is not None), default=None)
        for x, method in zip(xs, COLORS):
            value = row[method]
            text(x, 25.6 - i, "—" if value is None else f"{value:.1f}", value == best)


def boxes(ax, values):
    for j, (m, color) in enumerate(COLORS.items()):
        xs = np.array(list(values)) + (j - 2) * 0.85
        ys = [group.get(m, []) for group in values.values()]
        if not ys[0]:
            continue
        ax.boxplot(
            ys,
            positions=xs,
            widths=0.72,
            patch_artist=True,
            manage_ticks=False,
            showfliers=False,
            boxprops=dict(facecolor=color, alpha=0.14, edgecolor=".4"),
            medianprops=dict(color=".3"),
            whiskerprops=dict(color=".3"),
            capprops=dict(color=".3"),
        )
        ax.plot(
            xs, np.mean(ys, axis=1), "^", ms=6, color=color, mec="white", mew=0.5, label=LABELS[m]
        )
    ax.set(
        title="BBH (all tasks aggregated)",
        xlabel="selection_percentage",
        ylabel="failure_percentage",
        xticks=list(values),
        xlim=(2.5, 52.5),
    )
    ax.set_ylim(0, max(63, ax.get_ylim()[1]))
    ax.legend(loc="upper left")


def curve(ax, name, values, n):
    for m, color in COLORS.items():
        if not n:
            ax.text(0.5, 0.5, "No failures", transform=ax.transAxes, ha="center")
            break
        y, sd = values[m]["mean"], values[m]["sd"]
        x = np.arange(len(y))
        ax.plot(x, y, color=color, label=LABELS[m], lw=0.95)
        if m != "tsdm":
            ax.fill_between(x, y - sd, y + sd, color=color, alpha=0.18, lw=0)
    ax.set(xlabel="percentage_N", ylabel="percentage_detected_failures")
    ax.set_title(f"{name} (failures={n}, tests=100)", fontsize=10, wrap=True)
    if n:
        ax.legend(title="method_type", loc="lower right", fontsize=8, title_fontsize=8)


def violins(ax, values):
    import seaborn as sns

    rows = [
        (m if m not in ("ncd", "sbert") else {"ncd": "NCD", "sbert": "sBERT"}[m], r, v)
        for m, refs in values.items()
        for r, scores in refs.items()
        for v in scores
    ]
    if rows:
        methods, refs, apfd = zip(*rows)
        sns.violinplot(
            x=list(apfd),
            y=list(methods),
            hue=list(refs),
            split=True,
            inner="quart",
            palette=["#72b6a1", "#e99675"],
            saturation=1,
            linewidth=0.85,
            ax=ax,
        )
        ax.legend(loc="lower right")
    ax.set(xlabel="APFD", ylabel="distance_function", xlim=(0, 100))


def draw(data, paper, failures, folder, k):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    note = f"BBH · k = {k}"
    fig, ax = plt.subplots(figsize=(7.3, 9.5))
    ax.set_title("TABLE I: Comparison of APFD for BBH tasks.", family="serif", fontsize=15)
    table(ax, data["table"], paper)
    save(fig, folder / "table-1", note + " · Full references")
    fig, ax = plt.subplots(figsize=(7.6, 3.8))
    boxes(ax, data["boxes"])
    save(
        fig, folder / "fig-2", note + " · Full references · Triangles show means across repetitions"
    )
    fig, axs = plt.subplots(1, 2, figsize=(9, 4.25))
    caption = note + " · Full references · Shading shows ±1 standard deviation"
    for ax, name in zip(axs, ["dyck_languages", "navigate"]):
        curve(ax, name, data["curves"][name], failures[name])
    save(fig, folder / "fig-3", caption)
    fig, ax = plt.subplots(figsize=(8, 3.55))
    violins(ax, data["violins"])
    save(fig, folder / "fig-4", note + " · Distribution of task means")
    (folder / "tasks").mkdir(exist_ok=True)
    for name, values in data["curves"].items():
        fig, ax = plt.subplots(figsize=(5.7, 4.4))
        curve(ax, name, values, failures[name])
        save(fig, folder / "tasks" / name, caption)
