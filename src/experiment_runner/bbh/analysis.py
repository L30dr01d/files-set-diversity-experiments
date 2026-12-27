from collections import defaultdict
from statistics import fmean

from art_filter.distances import METRICS


def score(order: list[str], failed: set[str]) -> tuple[float | None, list[int]]:
    if len(set(order)) != len(order) or not failed.issubset(order):
        raise ValueError("invalid order or failure IDs")
    counts = [0]
    positions = 0
    for position, key in enumerate(order, 1):
        counts.append(counts[-1] + (key in failed))
        if key in failed:
            positions += position
    if not failed:
        return None, counts
    n, m = len(order), len(failed)
    return 100 * (1 - positions / (n * m) + 1 / (2 * n)), counts


def holm(values):
    result = [0.0] * len(values)
    bound = 0.0
    for rank, i in enumerate(sorted(range(len(values)), key=values.__getitem__)):
        bound = max(bound, min(1.0, values[i] * (len(values) - rank)))
        result[i] = bound
    return result


def compare(rows: list[dict]) -> list[dict]:
    """Average over repetitions first. Each task contributes one pair."""
    from scipy.stats import wilcoxon

    groups = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if row["apfd"] is not None:
            key = (row["method"], row["references"], row["candidate_size"])
            groups[key][row["task"]].append(row["apfd"])
    output = []
    for k in (10, "all"):
        family = []
        pairs = [(("tsdm", "full", None), ("random", "full", None))]
        for metric in METRICS:
            full = (metric, "full", k)
            pairs.extend([(full, ("random", "full", None)), ((metric, "selective", k), full)])
        for left, right in pairs:
            a, b = groups[left], groups[right]
            tasks = sorted(a.keys() & b.keys())
            delta = [round(fmean(a[t]) - fmean(b[t]), 10) for t in tasks]
            nonzero = [d for d in delta if d]
            p = float(wilcoxon(nonzero, alternative="two-sided").pvalue) if nonzero else 1.0
            family.append(
                dict(
                    candidate_size=k,
                    method=left[0],
                    references=left[1],
                    baseline=right[0],
                    n=len(delta),
                    nonzero=len(nonzero),
                    mean_difference=fmean(delta) if delta else None,
                    p=p if delta else None,
                )
            )
        valid = [r for r in family if r["n"]]
        for r, v in zip(valid, holm([r["p"] for r in valid])):
            r["holm_p"] = v
        output.extend(family)
    return output
