from random import Random

import pytest

from levassor_measure import score as original
from levassor_v2 import score


def test_empty_inputs(tmp_path):
    with pytest.raises(ValueError, match="no regular files"):
        score(tmp_path)
    (tmp_path / "empty").touch()
    assert score(tmp_path) == 0


def test_blend_and_duplicates(tmp_path):
    # Two distinct shingles with frequencies 2 and 1.
    for i, data in enumerate([b"a", b"a", b"b"]):
        (tmp_path / str(i)).write_bytes(data)
    before = score(tmp_path)
    assert before == pytest.approx(0.75 * original(tmp_path) + 0.25 * 0.75)
    for i, data in enumerate([b"a", b"a", b"b"]):
        (tmp_path / f"copy{i}").write_bytes(data)
        assert score(tmp_path) <= before
    assert score(tmp_path) == pytest.approx(before / 2)


def test_one_byte_variants_hit_cap(tmp_path):
    base = Random(21).randbytes(1023)
    for i in range(100):
        (tmp_path / str(i)).write_bytes(base + bytes([i]))
    assert score(tmp_path) == pytest.approx(1.5 * original(tmp_path))
    assert score(tmp_path) < 0.02


def test_sampled_frequencies_are_order_independent(tmp_path):
    rng = Random(42)
    a, b = rng.randbytes(32000), rng.randbytes(32000)
    path = tmp_path / "1"
    path.write_bytes(a)
    (tmp_path / "2").write_bytes(b)
    assert 0.97 < score(tmp_path) <= 1
    (tmp_path / "3").write_bytes(a)
    value = score(tmp_path)
    assert 0.64 < value < 0.72
    path.rename(tmp_path / "4")
    assert score(tmp_path) == value
