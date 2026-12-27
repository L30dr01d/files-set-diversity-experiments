"""Aggregate equal-weighted BBH tasks without running models or selectors."""

import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import fmean

import numpy as np
from art_filter.distances import METRICS

from .analysis import compare
from .plots import COLORS, draw
from .storage import settings, validate


def summarize(tasks: list[dict]) -> dict:
    table, curves, means = {}, {}, []
    boxes = {i: defaultdict(list) for i in range(5, 51, 5)}
    violins = {m: {"full": [], "selective": []} for m in METRICS}
    for task in tasks:
        name = task["task"]
        failures = len(task["failed"])
        table[name] = {}
        curves[name] = {}
        grouped = defaultdict(list)
        for row in task["rows"]:
            grouped[row["method"], row["references"]].append(row)
        for (method, ref), rows in grouped.items():
            mean = fmean(r["apfd"] for r in rows) if failures else None
            means.append(dict(task=name, method=method, references=ref, apfd=mean))
            if method in METRICS and failures:
                violins[method][ref].append(mean)
            if ref != "full" or method not in COLORS:
                continue
            table[name][method] = mean
            if failures:
                values = np.array([r["counts"] for r in rows]) * 100.0 / failures
                curves[name][method] = dict(
                    mean=values.mean(axis=0), sd=values.std(axis=0, ddof=int(len(rows) > 1))
                )
                for budget, groups in boxes.items():
                    prefix = budget * (values.shape[1] - 1) // 100
                    groups[method].append(values[:, prefix])
    for groups in boxes.values():
        for method, values in groups.items():
            groups[method] = np.mean(values, axis=0).tolist()
    return dict(table=table, curves=curves, boxes=boxes, violins=violins, means=means)


def write_csv(path, rows):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def read_tasks(results, names, expected_seed=None):
    file = results / "manifest.json"
    if not file.exists():
        raise ValueError("no complete BBH campaign")
    manifest = json.loads(file.read_text())
    if set(manifest) != set(names):
        raise ValueError("missing or unexpected BBH tasks")
    tasks = []
    for name in names:
        data = json.loads((results / f"{name}.json").read_bytes())
        metadata = {k: v for k, v in data.items() if k != "rows"}
        required = {"task", "ids", "failed", "settings", "counts", "digest", "vector_hash"}
        if set(metadata) != required or metadata != manifest[name]:
            raise ValueError(f"incomplete or mixed BBH metadata at {name}")
        recorded = data["settings"]
        seed = recorded.get("seed")
        supported = settings(seed)
        counts = data["counts"].get("original", {})
        if (
            type(seed) is not int
            or (expected_seed is not None and seed != expected_seed)
            or set(recorded) != set(supported)
            or set(recorded["versions"]) != set(supported["versions"])
            or any(
                recorded[k] != supported[k] for k in ("schema", "threshold", "model", "revision")
            )
            or data["task"] != name
            or counts.get("inputs") != len(data["ids"])
            or counts.get("failures") != len(data["failed"])
            or data["ids"] != [f"{i:04}" for i in range(len(data["ids"]))]
            or (tasks and recorded != tasks[0]["settings"])
        ):
            raise ValueError(f"mixed or unsupported BBH campaign at {name}")
        validate(data)
        tasks.append(data)
    return tasks


def render(results: Path, output: Path, expected_seed: int | None = None) -> None:
    with Path(__file__).with_name("published.csv").open() as f:
        paper = {row["task"]: row for row in csv.DictReader(f)}
    tasks = read_tasks(results, paper, expected_seed)
    if sum(len(t["ids"]) for t in tasks) != 6261:
        raise ValueError("expected all 6261 BBH inputs")
    output.mkdir(parents=True, exist_ok=True)
    stats, counts = [], []
    for task in tasks:
        for scope, c in task["counts"].items():
            rate = c["failures"] / c["inputs"]
            counts.append(
                dict(
                    task=task["task"],
                    scope=scope,
                    **c,
                    failure_rate=rate,
                    min_apfd=50 * rate if rate else None,
                    max_apfd=100 - 50 * rate if rate else None,
                )
            )
        for row in task["rows"]:
            stats.append(
                dict(
                    task=task["task"],
                    **{key: row[key] for key in ("method", "references", "candidate_size", "apfd")},
                )
            )
    write_csv(output / "accuracy.csv", counts)
    write_csv(output / "wilcoxon.csv", compare(stats))
    folder = output / "k-all"
    folder.mkdir(exist_ok=True)
    data = summarize(tasks)
    write_csv(folder / "apfd.csv", data["means"])
    deltas = []
    for name, values in data["table"].items():
        for method, value in values.items():
            published = float(paper[name][method])
            deltas.append(
                dict(
                    task=name,
                    method=method,
                    published=published,
                    observed=value,
                    delta=value - published if value is not None else None,
                )
            )
    write_csv(folder / "comparison.csv", deltas)
    totals = {t["task"]: (len(t["failed"]), len(t["ids"])) for t in tasks}
    draw(data, paper, totals, folder)
