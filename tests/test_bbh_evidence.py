import random
from dataclasses import replace

import numpy as np
import pytest

from experiment_runner.bbh import evidence as e


def test_sample():
    rows = [dict(task="navigate", index=i) for i in range(250)]
    want = random.Random("36:2025:navigate").sample(rows, 100)
    assert e.sample(rows[::-1], 2025) == sorted(r["index"] for r in want)


def test_cache(tmp_path, monkeypatch):
    pool = e.Pool("x", {"1": b"hello"}, {"1": 1}, {}, "abc")
    calls = []

    def fake(texts):
        calls.append(texts)
        return np.zeros((len(texts), 384))

    monkeypatch.setattr(e, "encode", fake)
    for p in (pool, pool, replace(pool, digest="new")):
        e.embeddings([p], tmp_path)
    assert len(calls) == 2
    monkeypatch.setattr(e, "REV", "changed")
    e.embeddings([pool], tmp_path)
    assert len(calls) == 3


@pytest.mark.parametrize("field", ["expected", "failed", "trials", "correctness_ratio"])
def test_corrupt(field):
    row = dict(expected="a", failed=False, trials=[1, 2, 3], correctness_ratio=1, repeats=3)
    row[field] = None
    with pytest.raises(ValueError):
        e.verify(row, "a", [1, 2, 3], 1)


def test_partial_embedding_recovery(tmp_path, monkeypatch):
    pools = [e.Pool(name, {"1": name.encode()}, {"1": 1}, {}, name) for name in "ab"]
    calls = []

    def encode(texts):
        calls.append(texts)
        return np.ones((len(texts), 384))

    monkeypatch.setattr(e, "encode", encode)
    files = e.embeddings(pools, tmp_path)
    assert calls == [["a"], ["b"]]
    np.save(files["a"], np.zeros((1, 384)))
    e.embeddings(pools, tmp_path)
    assert calls[-1] == ["a"] and np.load(files["a"]).all()
    files["b"].write_bytes(b"partial")
    e.embeddings(pools, tmp_path)
    assert calls == [["a"], ["b"], ["a"], ["b"]]
