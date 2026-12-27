"""Adaptive maximin ordering over stable IDs."""

from collections.abc import Callable, Iterator, Mapping, Sequence
from random import Random
from typing import Literal


def _ratio(value, key):
    if not isinstance(value, (float, int)) or not 0 <= value <= 1:
        raise ValueError(f"invalid correctness ratio for {key}")
    return value


def select(
    ids: Sequence[str],
    distance: Callable[[str, str], float],
    *,
    candidate_size: int | Literal["all"] = 10,
    references: str = "full",
    seed: int = 0,
    limit: int | None = None,
    threshold: float = 0.5,
    labels: Mapping[str, float] | None = None,
    feedback: Callable[[str], float] | None = None,
) -> Iterator[str]:
    """Yield each selected ID after its feedback has been recorded."""
    pool = sorted(ids)
    if len(set(pool)) != len(pool):
        raise ValueError("duplicate IDs")
    if limit is None:
        limit = len(pool)
    if type(limit) is not int or not 0 <= limit <= len(pool):
        raise ValueError("invalid selection limit")
    if candidate_size != "all" and (type(candidate_size) is not int or candidate_size < 1):
        raise ValueError("invalid candidate size")
    if references not in ("full", "selective"):
        raise ValueError("invalid reference strategy")
    _ratio(threshold, "threshold")
    if labels is not None and feedback is not None:
        raise ValueError("use only one feedback source")
    if labels is not None:
        for key in pool:
            _ratio(labels.get(key), key)
        feedback = labels.__getitem__
    if references == "selective" and feedback is None:
        raise ValueError("selective mode requires feedback")

    rng = Random(seed)
    scores = dict.fromkeys(pool, float("inf"))
    for step in range(limit):
        candidates = (
            pool
            if candidate_size == "all" or candidate_size >= len(pool)
            else rng.sample(pool, candidate_size)
        )
        best = max(map(scores.__getitem__, candidates))
        chosen = rng.choice([i for i in candidates if scores[i] == best])
        pool.remove(chosen)
        try:
            ratio = _ratio(feedback(chosen), chosen) if feedback is not None else 1
        except Exception as exc:
            raise ValueError(f"feedback failed for {chosen}: {exc}") from exc
        yield chosen
        if step + 1 < limit and (references == "full" or ratio >= threshold):
            for i in pool:
                scores[i] = min(scores[i], distance(i, chosen))
