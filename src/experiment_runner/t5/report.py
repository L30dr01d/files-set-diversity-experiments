"""Validate t5 result cells and summarize paired trials."""

import json
import math
import re
import sys
from html import escape
from itertools import groupby, product
from pathlib import Path
from statistics import mean, stdev

from experiment_runner.config import Experiment

from . import corpus
from .trial import METHODS

_QUERY_COUNT = 450
_REFERENCE_COUNT = 4000
_SPLIT_SIZES = {"queries": _QUERY_COUNT, "references": _REFERENCE_COUNT, "unused": 7}


def _number(value: object, upper: float = math.inf) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= upper


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_payload(payload: dict, seed: int, method: str) -> frozenset[str]:
    revision = payload["revision"]
    if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("invalid revision")
    if payload["corpus_sha1"] != corpus.ZIP_SHA1:
        raise ValueError("wrong t5 ZIP checksum")
    if type(payload["workers"]) is not int or payload["workers"] < 1 or not _text(payload["cpu_model"]):
        raise ValueError("invalid worker or CPU metadata")

    versions = payload["versions"]
    version_fields = {"python", "levassor"} if method == "levassor" else {"python", "compiler", "encoding"}
    if (not isinstance(versions, dict) or versions.keys() != version_fields
            or not all(_text(value) for value in versions.values())
            or (method != "levassor" and versions["encoding"] != "lowercase hex")):
        raise ValueError("invalid versions")

    split = payload["manifest"]
    if not isinstance(split, dict) or split.keys() != _SPLIT_SIZES.keys():
        raise ValueError("invalid manifest sections")
    paths = []
    for section, size in _SPLIT_SIZES.items():
        entries = split[section]
        if (not isinstance(entries, list) or len(entries) != size
                or any(not _text(name) or name.endswith("/") for name in entries)):
            raise ValueError(f"invalid manifest {section}")
        paths.extend(entries)
    if len(set(paths)) != len(paths):
        raise ValueError("manifest entries overlap")
    corpus.validate_members(paths)
    corpus.validate_suffix_counts(paths)
    if corpus.manifest(paths, seed) != {**split, "digest": payload["manifest_sha256"]}:
        raise ValueError("invalid manifest order or checksum")

    comparisons = payload["comparisons"]
    if type(comparisons) is not int or comparisons != _QUERY_COUNT * _REFERENCE_COUNT:
        raise ValueError("invalid comparison count")
    for field in ("classification_s", "preprocessing_s"):
        if not _number(payload[field]):
            raise ValueError(f"invalid {field}")

    predictions = payload["predictions"]
    if not isinstance(predictions, list) or len(predictions) != _QUERY_COUNT:
        raise ValueError("invalid prediction count")
    reference_labels = [corpus.label(name) for name in split["references"]]
    correct = 0
    for index, prediction in enumerate(predictions):
        query, reference = prediction["query"], prediction["reference"]
        if (type(query) is not int or query != index or type(reference) is not int
                or not 0 <= reference < _REFERENCE_COUNT or not _number(prediction["distance"], 1)):
            raise ValueError(f"invalid winner at query {index}")
        truth = corpus.label(split["queries"][index])
        predicted = reference_labels[reference]
        if prediction["truth"] != truth or prediction["prediction"] != predicted:
            raise ValueError(f"invalid labels at query {index}")
        correct += truth == predicted
    if type(payload["correct"]) is not int or payload["correct"] != correct:
        raise ValueError("wrong correct count")
    return frozenset(paths)


def collect(exp: Experiment, directory: Path) -> dict[tuple[str, int], dict]:
    """Collect valid cells even when some trials have yet to finish."""
    cells = {}
    revision = None
    workers = None
    universe = None
    versions = {}
    for path in sorted(directory.glob(f"**/{exp.id}/*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            payload = record["payload"]
            method, seed = payload["method"], payload["seed"]
            if (method not in METHODS or type(seed) is not int or seed not in corpus.SEEDS
                    or record["experiment"] != exp.id or record["dataset"] != "t5"
                    or record["column"] != method
                    or record["measurement"] != f"{exp.id}.{method}.seed-{seed}"):
                raise ValueError("invalid result coordinates")
            key = method, seed
            if key in cells:
                raise ValueError(f"duplicate result for {method}, seed {seed}")
            sample = _validate_payload(payload, seed, method)
            if revision is not None and revision != payload["revision"]:
                raise ValueError("inconsistent revisions")
            revision = payload["revision"]
            if workers is not None and workers != payload["workers"]:
                raise ValueError("inconsistent worker counts")
            workers = payload["workers"]
            if universe is not None and universe != sample:
                raise ValueError("inconsistent sample universe")
            universe = sample
            # Python is shared. Only native trials report the compiler and encoding.
            for field, value in payload["versions"].items():
                if versions.setdefault(field, value) != value:
                    raise ValueError(f"inconsistent {field} versions")
            cells[key] = payload
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValueError(f"invalid t5 cell in {path}: {exc}") from exc
    return cells


def paired_p(differences: list[int]) -> float | None:
    """Return a two-sided signed-rank p-value by exact sign enumeration."""
    ordered = sorted((value for value in differences if value), key=abs)
    if not ordered:
        return None

    ranks = []
    observed = 0
    first = 1
    for _, tied in groupby(ordered, key=abs):
        group = list(tied)
        last = first + len(group) - 1
        doubled_rank = first + last
        ranks.extend([doubled_rank] * len(group))
        observed += sum(doubled_rank if value > 0 else -doubled_rank for value in group)
        first = last + 1
    extreme = sum(
        abs(sum(sign * rank for sign, rank in zip(signs, ranks, strict=True))) >= abs(observed)
        for signs in product((-1, 1), repeat=len(ranks))
    )
    return extreme / 2 ** len(ranks)


def _statistics(values: list[float]) -> dict[str, float]:
    return {"mean": mean(values), "sd": stdev(values)}


def summarize(cells: dict) -> dict:
    """Summarize only a complete set of 40 validated trials."""
    expected = {(method, seed) for method in METHODS for seed in corpus.SEEDS}
    if cells.keys() != expected:
        raise ValueError("a complete t5 report requires all 40 trials")
    baseline = [cells["lzjd", seed]["correct"] for seed in corpus.SEEDS]
    report = {}
    for method in METHODS:
        trials = [cells[method, seed] for seed in corpus.SEEDS]
        counts = [trial["correct"] for trial in trials]
        report[method] = {
            "classification_s": _statistics([trial["classification_s"] for trial in trials]),
            "accuracy_pct": _statistics([100 * count / _QUERY_COUNT for count in counts]),
            "paired_p": paired_p([count - base for count, base in zip(counts, baseline, strict=True)]),
            "preprocessing_s": _statistics([trial["preprocessing_s"] for trial in trials]),
        }
    return report


_METHOD_LABELS = {"lzjd": "LZJD", "mlzjd1": "MLZJD1", "mlzjd2": "MLZJD2", "levassor": "Levassor"}


def _table(report: dict) -> str:
    def estimate(method: str, field: str) -> str:
        stats = report[method][field]
        return f'{stats["mean"]:.2f} ({stats["sd"]:.2f})'

    def p_value(method: str) -> str:
        if method == "lzjd":
            return "—"
        p = report[method]["paired_p"]
        return "identical" if p is None else f"{p:.3f}"

    headers = "".join(f'<th scope="col">{escape(_METHOD_LABELS[method])}</th>' for method in METHODS)
    rows = []
    for label, values in (
        ("Classification time, s", [estimate(method, "classification_s") for method in METHODS]),
        ("Accuracy, %", [estimate(method, "accuracy_pct") for method in METHODS]),
        ("Accuracy p-value vs LZJD", [p_value(method) for method in METHODS]),
        ("Preprocessing time, s", [estimate(method, "preprocessing_s") for method in METHODS]),
    ):
        data = "".join(f"<td>{escape(value)}</td>" for value in values)
        rows.append(f'<tr><th scope="row">{escape(label)}</th>{data}</tr>')
    return f"""
<div class="table-scroll" role="region" aria-label="Classification results" tabindex="0">
<table>
  <caption>{len(corpus.SEEDS)} trials · {_REFERENCE_COUNT:,} references and {_QUERY_COUNT:,}
    queries per trial · {len(corpus.SUFFIX_COUNTS)} classes · Seeds {corpus.SEEDS.start}–{corpus.SEEDS.stop - 1}</caption>
  <thead><tr><th scope="col">Per trial</th>{headers}</tr></thead>
  <tbody>{"".join(rows)}</tbody>
</table>
</div>
<p>Mean (SD). Accuracy SD is in percentage points. P-values are from a two-sided paired Wilcoxon signed-rank test.</p>
"""


def render_table(exp: Experiment, results_dir: Path, output_dir: Path) -> None:
    """Write the t5 gallery table or a status page for unavailable results."""
    try:
        cells = collect(exp, results_dir)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        content = "<p>The t5 report is invalid. Check the aggregation log for details.</p>"
    else:
        missing = [
            f"<li>{escape(_METHOD_LABELS[method])}, seed {seed}</li>"
            for method in METHODS for seed in corpus.SEEDS if (method, seed) not in cells
        ]
        content = (
            f'<p>Missing trials</p><ul>{"".join(missing)}</ul>'
            if missing else _table(summarize(cells))
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"{exp.id}.html").write_text(f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>t5 file classification</title>
<style>
  body {{ margin: 1rem; color: #26394a; background: white; font: 1rem system-ui, sans-serif; }}
  h1 {{ font-size: 1.25rem; }}
  .table-scroll {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }}
  caption {{ text-align: left; padding-block: .5rem; }}
  th, td {{ padding: .55rem .65rem; border-bottom: 1px solid #dfe6ed; text-align: right; white-space: nowrap; }}
  thead th {{ background: #edf4fa; }}
  tr > :first-child {{ text-align: left; }}
</style>
</head>
<body>
<h1>t5 file classification · 1-NN</h1>
{content}
</body>
</html>
""", encoding="utf-8")
