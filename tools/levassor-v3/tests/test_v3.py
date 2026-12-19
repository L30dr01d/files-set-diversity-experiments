from itertools import combinations

import numpy as np
import pytest

from levassor_v3 import _different_pairs, score


def test_directory_and_empty_files(tmp_path):
    with pytest.raises(ValueError, match="not a directory"):
        score(tmp_path / "missing")
    with pytest.raises(ValueError, match="no regular files"):
        score(tmp_path)
    (tmp_path / "empty").touch()
    assert score(tmp_path) == 0
    (tmp_path / "a").write_bytes(b"\x00")
    assert score(tmp_path) == 0
    (tmp_path / "b").write_bytes(b"\xff")
    assert score(tmp_path) == 1


def test_copies_and_renaming(tmp_path):
    a = tmp_path / "a"
    a.write_bytes(bytes(range(100)))
    (tmp_path / "b").write_bytes(a.read_bytes())
    assert score(tmp_path) == 0
    (tmp_path / "c").write_bytes(b"x")
    assert score(tmp_path) == 2 / 3
    a.rename(tmp_path / "z")
    assert score(tmp_path) == 2 / 3


def test_powered_overlap(tmp_path):
    # 100 windows each, 40 shared, J = 40/160.
    (tmp_path / "a").write_bytes(bytes(range(115)))
    (tmp_path / "b").write_bytes(bytes(range(60, 175)))
    estimate = score(tmp_path)
    assert estimate == pytest.approx(0.75**4, abs=0.08)
    (tmp_path / "a").rename(tmp_path / "z")
    assert score(tmp_path) == estimate


def test_partial_matches_and_multiplicity():
    rows = np.random.default_rng(42).integers(0, 4, size=(100, 4), dtype=np.uint64)
    expected = sum(all(a != b) for a, b in combinations(rows, 2))
    assert _different_pairs(rows) == expected
