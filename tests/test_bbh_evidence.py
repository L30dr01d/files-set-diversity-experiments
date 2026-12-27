from pathlib import Path
from dataclasses import replace

import numpy as np
import pytest

from experiment_runner.bbh import evidence as e


def test_complete_tasks():
    root = Path(__file__).resolve().parents[1]
    if not (root / "output/bbh/bbh.zip").exists():
        pytest.skip("requires pinned BBH archive")
    pools = e.load(root)
    assert len(pools) == 26 and all(p.task != "web_of_lies" for p in pools)
    assert sum(len(p.items) for p in pools) == 6261
    for pool in pools:
        counts = pool.counts["original"]
        assert list(pool.items) == [f"{i:04}" for i in range(counts["inputs"])]
        assert pool.items.keys() == pool.ratios.keys()
        assert sum(r < 0.5 for r in pool.ratios.values()) == counts["failures"]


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
