"""Precomputed sketches for the existing Levassor measure."""

from dataclasses import dataclass
from pathlib import Path

from levassor_measure.hll import HyperLogLog
from levassor_measure.shingles import file_shingles


@dataclass(frozen=True, slots=True)
class Sketch:
    registers: bytes
    unique_count: int


def prepare_file(path: Path) -> Sketch:
    hashes = file_shingles(path.read_bytes())
    count = len(hashes)
    sketch = HyperLogLog(p=14)
    for hashed in hashes:
        sketch.add(hashed)
    del hashes
    return Sketch(bytes(sketch.registers), count)


def distance(a: Sketch, b: Sketch) -> float:
    denom = a.unique_count + b.unique_count
    if denom == 0:
        return 0.0
    sketch = HyperLogLog(p=14)
    sketch.registers = [
        left if left >= right else right
        for left, right in zip(a.registers, b.registers)
    ]
    value = sketch.cardinality() / denom
    return float(min(1.0, max(0.0, value)))
