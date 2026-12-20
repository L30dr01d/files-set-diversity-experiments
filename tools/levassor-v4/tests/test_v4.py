from pathlib import Path
from random import Random

import pytest

from levassor_v4 import score


def test_empty_and_short_files(tmp_path):
    with pytest.raises(ValueError, match="no regular files"):
        score(tmp_path)
    (tmp_path / "empty").touch()
    assert score(tmp_path) == 0
    (tmp_path / "one").write_bytes(b"a")
    (tmp_path / "two").write_bytes(b"a")
    assert score(tmp_path) == 0
    (tmp_path / "two").write_bytes(b"b")
    assert score(tmp_path) == 1


def test_cosine_then_power(tmp_path):
    # 10 shared windows out of 100 and 25, hence cosine = 0.2.
    (tmp_path / "a").write_bytes(bytes(range(115)))
    (tmp_path / "b").write_bytes(bytes(range(90, 130)))
    assert score(tmp_path) == pytest.approx(0.8**5, abs=0.005)


def test_outlier_copies_never_increase_diversity(tmp_path):
    for i in range(10):
        (tmp_path / str(i)).write_bytes(bytes(range(i, i + 100)))
    outlier = b"z" * 100
    (tmp_path / "z").write_bytes(outlier)
    baseline = previous = score(tmp_path)
    for i in range(1, 23):
        (tmp_path / f"copy{i}").write_bytes(outlier)
        current = score(tmp_path)
        assert 0 < current <= previous
        if i == 11:
            assert current == pytest.approx(baseline / 2)
        previous = current


def test_random_removal(tmp_path):
    rng = Random(42)
    paths = [tmp_path / str(i) for i in range(30)]
    for path in paths:
        path.write_bytes(rng.randbytes(4096))
    rng.shuffle(paths)
    while len(paths) >= 2:
        assert 0.98 < score(tmp_path) <= 1
        paths.pop().unlink()


def test_sv_ordering():
    datasets = Path(__file__).resolve().parents[3] / "datasets"
    random, caesar, different, similar, other, copies = (
        score(next(datasets.glob(f"{i:03}_*"))) for i in (1, 2, 3, 4, 5, 8)
    )
    assert 0.4 < random < 0.6
    assert caesar == pytest.approx(random, abs=0.005)
    assert copies + 0.1 < similar < min(random, other) < max(random, other) < different


def test_near_duplicate_weighs_more_than_arithmetic_mean(tmp_path):
    # Of the three pairs, only one shares windows (99 out of 100).
    (tmp_path / "a").write_bytes(bytes(range(115)))
    (tmp_path / "b").write_bytes(bytes(range(114)) + b"z")
    (tmp_path / "c").write_bytes(b"x" * 115)
    result = score(tmp_path)
    assert result == pytest.approx((1 - (0.99**2 / 3)**0.5)**5)
    assert result < (1 - 0.99 / 3)**5


def test_sampled_pairs_are_distinct_and_content_ordered(tmp_path, monkeypatch):
    import levassor_v4

    monkeypatch.setattr(levassor_v4, "_MAX_PAIRS", 50)
    pairs = list(levassor_v4._pairs(20))
    assert len(set(pairs)) == len(pairs) == 50
    assert all(0 <= j < i < 20 for i, j in pairs)
    for i in range(20):
        (tmp_path / str(i)).write_bytes(bytes(range(i, i + 40)))
    baseline = score(tmp_path)
    (tmp_path / "0").rename(tmp_path / "z")
    assert score(tmp_path) == baseline
    (tmp_path / "copy").write_bytes((tmp_path / "z").read_bytes())
    assert score(tmp_path) < baseline
