import argparse
import json
from pathlib import Path

from .distances import METRICS, MODEL, REV, encode, prepare
from .selection import select


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Print selected filenames in priority order")
    p.add_argument("folder", type=Path)
    p.add_argument("--distance", choices=METRICS, default="ncd")
    p.add_argument("--candidate-size", default="10")
    p.add_argument("--references", choices=["full", "selective"], default="full")
    p.add_argument("--labels", type=Path)
    p.add_argument("--threshold", type=float, default=0.5)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--limit", type=int)
    p.add_argument("--model", default=MODEL)
    p.add_argument("--revision", default=REV)
    a = p.parse_args(argv)
    try:
        items = {f.name: f.read_bytes() for f in sorted(a.folder.iterdir()) if f.is_file()}
        labels = json.loads(a.labels.read_text()) if a.labels else None
        if a.labels and not isinstance(labels, dict):
            p.error("expected JSON object of filename to correctness ratio")
        k = "all" if a.candidate_size == "all" else int(a.candidate_size)
        vectors = None
        if a.distance == "sbert" and items:
            values = encode(
                [b.decode() for b in items.values()], model=a.model, revision=a.revision
            )
            vectors = dict(zip(items, values, strict=True))
        distance = prepare(items, a.distance, vectors=vectors)
        for name in select(
            list(items),
            distance,
            candidate_size=k,
            references=a.references,
            labels=labels,
            threshold=a.threshold,
            limit=a.limit,
            seed=a.seed,
        ):
            print(name)
    except (ValueError, RuntimeError, OSError) as exc:
        p.error(str(exc))
    return 0
