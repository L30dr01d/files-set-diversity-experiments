from pathlib import Path
from random import Random

import pytest
from levassor_measure import score

from experiment_runner.t5.levassor import distance, prepare_file


@pytest.mark.parametrize(
    ("left", "right"),
    [
        pytest.param(b"", b"", id="two-empty"),
        pytest.param(b"", b"A" * 24, id="one-empty"),
        pytest.param(bytes(range(32)), bytes(range(32)), id="identical"),
        pytest.param(b"abc", b"abd", id="short"),
        pytest.param(b"\xff\xfe" * 12, b"\xff\xfd" * 12, id="invalid-utf8"),
        pytest.param(b"abc" * 30, b"bca" * 15, id="repetition"),
        pytest.param(Random(2).randbytes(256), Random(3).randbytes(256), id="random"),
        pytest.param(bytes(range(48)), bytes(range(16, 64)), id="overlapping-windows"),
    ],
)
def test_equivalence(tmp_path: Path, left: bytes, right: bytes) -> None:
    pair_dir = tmp_path / "pair"
    pair_dir.mkdir()
    (pair_dir / "left").write_bytes(left)
    (pair_dir / "right").write_bytes(right)

    other_dir = tmp_path / "other"
    other_dir.mkdir()
    (other_dir / "left").write_bytes(left)
    (other_dir / "right").write_bytes(bytes(range(8, 64)))

    a = prepare_file(pair_dir / "left")
    b = prepare_file(pair_dir / "right")
    c = prepare_file(other_dir / "right")
    assert type(a.registers) is bytes
    assert type(b.registers) is bytes

    before = a.registers, b.registers
    for _ in range(2):
        assert distance(a, b) == distance(b, a) == score(pair_dir)
        assert (a.registers, b.registers) == before
        assert distance(a, c) == score(other_dir)
