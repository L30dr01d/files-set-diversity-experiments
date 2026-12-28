from __future__ import annotations

import lzma
import os
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from random import Random
from time import monotonic_ns

from panhard_filter.filter import minimum_index
from panhard_filter import FilterResult, FilterStep

_SCALE = 10**10


@dataclass(frozen=True)
class _Input:
    path: Path
    data: bytes
    size: int


@dataclass(frozen=True)
class _Candidate:
    path: Path
    omitted_size: int
    dpi: float
    rni: float


def _size(parts: Iterable[bytes]) -> int:
    stream = lzma.LZMACompressor(
        format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "preset": 6}]
    )
    return sum(len(stream.compress(part)) for part in parts) + len(stream.flush())


def _ratio(num: int, den: int) -> int:
    """bc scale=10 truncates toward zero, including for negative contributions."""
    magnitude = abs(num) * _SCALE // den
    return -magnitude if num < 0 else magnitude


def _worker_count(available: int) -> int:
    return max(1, available // 2)


def _available() -> int:
    if hasattr(os, "process_cpu_count"):
        count = os.process_cpu_count()
        if count:
            return count
    if hasattr(os, "sched_getaffinity"):
        try:
            return len(os.sched_getaffinity(0))
        except OSError:
            pass
    return os.cpu_count() or 1


def _pool(workers: int | None):
    if workers is None:
        workers = _worker_count(_available())
    if type(workers) is not int or workers < 1:
        raise ValueError("workers must be a positive integer")
    return nullcontext() if workers == 1 else ThreadPoolExecutor(max_workers=workers)


def _load(paths: Sequence[Path]) -> list[_Input]:
    inputs = []
    for path in paths:
        data = path.read_bytes()
        inputs.append(_Input(path, data, _size([data])))
    return inputs


def _omit(inputs: Sequence[_Input], index: int) -> int:
    return _size(item.data for i, item in enumerate(inputs) if i != index)


def _evaluate(
    inputs: Sequence[_Input], total: int, pool: ThreadPoolExecutor | None
) -> tuple[FilterStep, list[_Candidate]]:
    # Both maps yield in input order, even when a later omission finishes first.
    evaluate = map if pool is None else pool.map
    sizes = evaluate(partial(_omit, inputs), range(len(inputs)))
    candidates = []
    contribution = 0
    for item, size in zip(inputs, sizes, strict=True):
        delta = total - size
        contribution += delta
        dpi = (_SCALE - _ratio(size, total)) / _SCALE
        rni = _ratio(delta, item.size) / _SCALE
        candidates.append(_Candidate(item.path, size, dpi, rni))

    denominator = sum(item.size for item in inputs)
    diversity = _ratio(contribution, denominator) / _SCALE
    residual = (_SCALE - _ratio(total, denominator)) / _SCALE
    paths = tuple(item.path for item in inputs)
    return FilterStep(len(paths), diversity, paths, residual), candidates


def score(files_dir: Path, *, workers: int | None = None) -> float:
    """Score regular files in filename order."""
    if not files_dir.is_dir():
        raise ValueError(f"not a directory: {files_dir}")
    paths = sorted(path for path in files_dir.iterdir() if path.is_file())
    if not paths:
        raise ValueError(f"no regular files in {files_dir}")
    with _pool(workers) as pool:
        inputs = _load(paths)
        if len(inputs) == 1:
            return 0.0
        total = _size(item.data for item in inputs)
        step, _ = _evaluate(inputs, total, pool)
        return step.score


def filter_paths(
    paths: Sequence[Path],
    *,
    ranking: str,
    dont_stop: bool = False,
    seed: int | None = None,
    on_step: Callable[[FilterStep, int], None] | None = None,
    workers: int | None = None,
) -> FilterResult:
    """Eliminate in supplied order, retaining the first decrease as the stop point."""
    if len(paths) < 2:
        raise ValueError("need at least 2 files")
    if ranking not in ("dpi", "rni"):
        raise ValueError(f"unknown Panhard ranking method: {ranking}")

    rng = Random(seed)
    steps: list[FilterStep] = []
    stop = None
    start = monotonic_ns()
    with _pool(workers) as pool:
        inputs = _load([path.resolve() for path in paths])
        total = _size(item.data for item in inputs)
        while True:
            step, candidates = _evaluate(inputs, total, pool)
            steps.append(step)
            if on_step is not None:
                on_step(step, (monotonic_ns() - start) // 1_000_000)
            if stop is None and len(steps) > 1 and step.score < steps[-2].score:
                stop = step
                if not dont_stop:
                    break
            if len(inputs) == 2:
                break
            index = minimum_index([getattr(c, ranking) for c in candidates], rng)
            victim = candidates[index]
            inputs = [item for item in inputs if item.path != victim.path]
            if len(inputs) != len(candidates) - 1:
                raise RuntimeError(f"ranked file not in the set: {victim.path}")
            total = victim.omitted_size
            start = monotonic_ns()

    stop = stop or steps[-1]
    return FilterResult(list(stop.remaining), steps, stop.remaining_count)
