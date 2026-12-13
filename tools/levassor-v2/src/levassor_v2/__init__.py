"""Levassor with mild compensation for uneven shingle frequencies."""

from math import fsum
from pathlib import Path

from levassor_measure.hll import HyperLogLog
from levassor_measure.score import _list_files
from levassor_measure.shingles import file_shingles

_SAMPLE_SIZE = 8192


def score(files_dir: Path) -> float:
    """Return a diversity score in [0, 1] for the regular files in files_dir."""
    sketch = HyperLogLog(p=14)
    total = 0
    frequencies: dict[int, int] = {}
    threshold = 1 << 64
    for path in _list_files(files_dir):
        hashes = file_shingles(path.read_bytes())
        total += len(hashes)
        for hashed in hashes:
            sketch.add(hashed)
            if hashed < threshold:
                frequencies[hashed] = frequencies.get(hashed, 0) + 1
                # Thresholds only shrink, so retained hashes have complete counts.
                while len(frequencies) > _SAMPLE_SIZE:
                    threshold //= 2
                    frequencies = {h: f for h, f in frequencies.items() if h < threshold}

    if not total:
        return 0.0
    original = min(1.0, sketch.cardinality() / total)
    if not frequencies:
        return original
    rarity = fsum(1 / f for f in frequencies.values()) / len(frequencies)
    return min(1.5 * original, 0.75 * original + 0.25 * rarity)
