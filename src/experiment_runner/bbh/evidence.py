"""Read-only replay of the project's three-trial BBH evidence."""

import json
import runpy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from random import Random

import numpy as np
from art_filter.distances import MODEL, REV, encode

from .storage import installed, save


@dataclass(frozen=True)
class Pool:
    task: str
    items: dict[str, bytes]
    ratios: dict[str, float]
    counts: dict
    digest: str


def sample(records: list[dict], seed: int) -> list[int]:
    rows = sorted(records, key=lambda r: r["index"])
    chosen = Random(f"36:{seed}:{rows[0]['task']}").sample(rows, 100)
    return sorted(r["index"] for r in chosen)


def verify(row, target, trials, ratio):
    if (
        row["expected"] != target
        or row["repeats"] != 3
        or row["trials"] != trials
        or row["correctness_ratio"] != ratio
        or row["failed"] != (ratio < 0.5)
    ):
        raise ValueError("BBH trial or label mismatch")


def _counts(rows):
    trials = [t for r in rows for t in r["trials"]]
    correct = sum(t["correct"] for t in trials)
    failures = sum(r["failed"] for r in rows)
    return dict(
        inputs=len(rows),
        failures=failures,
        passes=len(rows) - failures,
        correct=correct,
        incorrect=len(trials) - correct,
        accuracy=correct / len(trials),
        format_errors=sum(t["status"] == "format_error" for t in trials),
    )


def load(root: Path, seed: int, *, write_manifest=False) -> list[Pool]:
    api = runpy.run_path(str(root / "tools/bbh.py"))
    cache = root / "output/bbh"
    data = api["dataset"](cache)
    del data["web_of_lies"]
    raw = (cache / "labels-3.jsonl").read_bytes()
    rows = list(map(json.loads, raw.splitlines()))
    labels = {(r["task"], r["index"]): r for r in rows}
    if len(data) != 26 or len(rows) != 6261 or len(labels) != len(rows):
        raise ValueError("expected 26 tasks and 6261 unique BBH inputs")
    digest = sha256(raw)
    for path, record, target in api["slots"](cache, data, 3):
        if "response" not in record:
            raise ValueError(f"missing response {path}")
        digest.update(json.dumps(record, sort_keys=True).encode())
        task, index, trial = record["task"], record["index"], record["trial"]
        if trial == 1:
            trials = []
        grade = api["grade"](task, target, record["response"]["choices"][0])
        trials.append(dict(trial=trial, raw=str(path.relative_to(cache)), **grade))
        if trial == 3:
            verify(labels[task, index], target, trials, sum(t["correct"] for t in trials) / 3)

    pools, manifest = [], {}
    for task, examples in sorted(data.items()):
        records = [labels[task, i] for i in range(len(examples))]
        indices = sample(records, seed)
        items = {f"{i:04}": examples[i]["input"].encode() for i in indices}
        ratios = {k: records[int(k)]["correctness_ratio"] for k in items}
        manifest[task] = {k: sha256(v).hexdigest() for k, v in items.items()}
        counts = dict(original=_counts(records), sample=_counts([records[i] for i in indices]))
        fingerprint = digest.copy()
        fingerprint.update(json.dumps(manifest[task]).encode())
        pools.append(Pool(task, items, ratios, counts, fingerprint.hexdigest()))
    file = root / f"datasets/bbh/pool-{seed}.json"
    if write_manifest:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(manifest, indent=2) + "\n")
    if not file.exists() or json.loads(file.read_text()) != manifest:
        raise ValueError(f"missing or changed sample manifest {file}")
    return pools


def embeddings(pools: list[Pool], cache: Path) -> dict[str, Path]:
    cache.mkdir(parents=True, exist_ok=True)
    settings = [
        MODEL,
        REV,
        "per-task-utf8-v2",
        *(
            installed(pkg)
            for pkg in ("sentence-transformers", "transformers", "torch", "tokenizers")
        ),
    ]
    paths = {}
    for pool in pools:
        ids = list(pool.items)
        key = sha256(json.dumps([settings, pool.digest, ids]).encode()).hexdigest()
        path = cache / f"{pool.task}-{key}.npy"
        paths[pool.task] = path
        sidecar = path.with_suffix(".json")
        if path.exists() and sidecar.exists():
            try:
                expected = dict(ids=ids, key=key, sha256=sha256(path.read_bytes()).hexdigest())
                if json.loads(sidecar.read_bytes()) == expected:
                    continue
            except ValueError:
                pass
        # Fixed batch composition also on partial recovery. The CPU encoder is shared.
        matrix = encode([x.decode() for x in pool.items.values()])
        if matrix.shape != (len(ids), 384) or not np.isfinite(matrix).all():
            raise ValueError(f"invalid embeddings for {pool.task}")
        temp = path.with_suffix(".tmp.npy")
        np.save(temp, matrix)
        temp.replace(path)
        save(sidecar, dict(ids=ids, key=key, sha256=sha256(path.read_bytes()).hexdigest()))
    return paths
