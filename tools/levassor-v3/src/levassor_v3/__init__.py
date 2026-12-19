"""Estimate mean fourth-power Jaccard distance with grouped MinHash."""

from collections import Counter
from itertools import combinations
from math import comb
from operator import itemgetter
from pathlib import Path

import numpy as np

from levassor_measure.score import _list_files
from levassor_measure.shingles import file_shingles

_GROUPS = 256
# Odd multipliers give permutations modulo 2**64. Fixed coefficients keep
# every file on the same permutations, even across processes and subsets.
_rng = np.random.PCG64(0)
_MULTIPLIERS = _rng.random_raw((_GROUPS, 4)) | 1
_OFFSETS = _rng.random_raw((_GROUPS, 4))


def _signature(hashes: set[int]) -> np.ndarray:
    values = np.fromiter(hashes, dtype=np.uint64, count=len(hashes))
    minima = np.full((_GROUPS, 4), np.iinfo(np.uint64).max, dtype=np.uint64)
    # Bound the temporary array even for files with many distinct windows.
    for start in range(0, len(values), 128):
        ranks = values[start:start + 128, None, None] * _MULTIPLIERS
        ranks += _OFFSETS
        np.minimum(minima, ranks.min(axis=0), out=minima)
    return minima


def _different_pairs(group: np.ndarray) -> int:
    """Count pairs differing in all four columns by inclusion-exclusion."""
    rows = group.tolist()
    total = comb(len(rows), 2)
    for size in range(1, 5):
        for columns in combinations(range(4), size):
            counts = Counter(map(itemgetter(*columns), rows))
            total += (-1)**size * sum(comb(n, 2) for n in counts.values() if n > 1)
    return total


def score(files_dir: Path) -> float:
    """Return diversity in [0, 1], ignoring files without windows."""
    paths = _list_files(files_dir)
    signatures = np.empty((len(paths), _GROUPS, 4), dtype=np.uint64)
    count = 0
    for path in paths:
        hashes = file_shingles(path.read_bytes())
        if hashes:
            signatures[count] = _signature(hashes)
            count += 1
    if count < 2:
        return 0.0
    different = sum(_different_pairs(group) for group in signatures[:count].swapaxes(0, 1))
    return different / (_GROUPS * comb(count, 2))
