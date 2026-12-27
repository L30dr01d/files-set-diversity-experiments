"""Self-contained task checkpoints, validated before reuse or aggregation."""

import json
import platform
from functools import cache
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from itertools import product
from pathlib import Path

from art_filter.distances import METRICS, MODEL, REV

from .analysis import score


def installed(pkg):
    try:
        return version(pkg)
    except PackageNotFoundError:
        return None


@cache
def settings(seed):
    versions = {
        pkg: installed(pkg)
        for pkg in ("numpy", "torch", "sentence-transformers", "transformers", "tokenizers")
    }
    return dict(
        schema=1,
        seed=seed,
        threshold=0.5,
        model=MODEL,
        revision=REV,
        versions=versions,
        python=platform.python_version(),
    )


def seed_for(seed, task, rep):
    return int.from_bytes(sha256(f"{seed}:{task}:{rep}".encode()).digest()[:8], "big")


def configurations():
    yield "tsdm", "full", None, 0
    for rep in range(100):
        yield "random", "full", None, rep
        yield from product(METRICS, ("full", "selective"), (10, "all"), [rep])


def metadata(pool, vectors, seed):
    return dict(
        task=pool.task,
        ids=list(pool.items),
        digest=pool.digest,
        vector_hash=sha256(vectors.read_bytes()).hexdigest(),
        counts=pool.counts,
        settings=settings(seed),
        failed=sorted(k for k, v in pool.ratios.items() if v < 0.5),
    )


def validate(data):
    ids = set(data["ids"])
    failed = set(data["failed"])
    if len(ids) != len(data["ids"]) or not failed <= ids:
        raise ValueError("invalid sample")
    for row, config in zip(data["rows"], configurations(), strict=True):
        key = tuple(row[k] for k in ("method", "references", "candidate_size", "repetition"))
        seed = seed_for(data["settings"]["seed"], data["task"], config[-1])
        if key != config or set(row["order"]) != ids or row["seed"] != seed:
            raise ValueError("unexpected run key, order or seed")
        if score(row["order"], failed) != (row["apfd"], row["counts"]):
            raise ValueError("inconsistent scores")


def reusable(path: Path, expected: dict) -> bool:
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_bytes())
        if any(data[k] != v for k, v in expected.items()):
            return False
        validate(data)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return True


def save(path: Path, data: dict):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False))
    tmp.replace(path)
