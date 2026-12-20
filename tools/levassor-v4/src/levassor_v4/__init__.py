"""Duplicate-aware diversity from RMS cosine similarity of shingle sets."""

from functools import lru_cache
from hashlib import blake2b
from math import comb, fsum, isqrt, sqrt
from pathlib import Path
from random import Random

import numpy as np

from levassor_measure.score import _list_files

_MAX_PAIRS = 32_768


def _mix(x: np.ndarray) -> np.ndarray:
    """SplitMix64 finalizer, with unsigned wraparound."""
    x = (x ^ (x >> 30)) * np.uint64(0xBF58476D1CE4E5B9)
    x = (x ^ (x >> 27)) * np.uint64(0x94D049BB133111EB)
    return x ^ (x >> 31)


def _windows(data: bytes) -> np.ndarray:
    """Sorted distinct hashes of 16-byte windows, or one for a short file."""
    if len(data) < 16:
        return np.frombuffer(blake2b(data, digest_size=8).digest(), dtype="<u8")
    words = np.ndarray((len(data) - 7,), dtype="<u8", buffer=data, strides=(1,))
    return np.unique(_mix(_mix(words[:-8]) + words[8:]))


def _squared_cosine(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) > len(b):
        a, b = b, a
    indices = np.searchsorted(b, a)
    shared = np.count_nonzero(a == b.take(indices, mode="clip"))
    return shared**2 / (len(a) * len(b))


def _pairs(unique: int):
    """Sample unordered pairs without constructing a quadratic index."""
    count = comb(unique, 2)
    if count <= _MAX_PAIRS:
        for i in range(1, unique):
            for j in range(i):
                yield i, j
        return

    # Row i of the lower triangle starts at index i * (i - 1) / 2.
    for index in sorted(Random(42).sample(range(count), _MAX_PAIRS)):
        i = (1 + isqrt(1 + 8 * index)) // 2
        yield i, index - i * (i - 1) // 2


def score(files_dir: Path) -> float:
    """Score nonempty files in a directory on an absolute [0, 1] scale."""
    contents = {}
    total = largest = 0
    for path in _list_files(files_dir):
        data = path.read_bytes()
        if data:
            total += 1
            largest = max(largest, len(data))
            contents[blake2b(data, digest_size=16).digest()] = path

    unique = len(contents)
    if unique < 2:
        return 0.0
    # Sorting by content keeps the sample unchanged by renames and copies.
    paths = [contents[key] for key in sorted(contents)]

    # At most one uint64 per input byte. Target 64 MiB of cached hashes.
    cache_size = max(2, min(256, (64 << 20) // (8 * largest)))

    @lru_cache(maxsize=cache_size)
    def windows(i: int) -> np.ndarray:
        return _windows(paths[i].read_bytes())

    squared = fsum(_squared_cosine(windows(i), windows(j)) for i, j in _pairs(unique))
    rms = sqrt(squared / min(comb(unique, 2), _MAX_PAIRS))
    fraction = unique / total
    return (1 - rms)**5 * min(fraction, (1 + fraction**8) / 2)
