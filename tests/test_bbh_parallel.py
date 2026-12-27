import json
import multiprocessing
import os
from dataclasses import replace

import numpy as np
import pytest

from experiment_runner.bbh import run
from experiment_runner.bbh.evidence import Pool
from experiment_runner.bbh.storage import validate


def overlap(job):
    barrier, value = job
    barrier.wait(timeout=30)
    return os.getpid(), value


def test_overlap(monkeypatch):
    # Spawn imports by module name. pytest's importlib mode creates a synthetic tests package.
    monkeypatch.syspath_prepend(str(__import__("pathlib").Path(__file__).parent))
    from test_bbh_parallel import overlap

    with multiprocessing.Manager() as manager:
        barrier = manager.Barrier(2)
        results = list(run.distribute(overlap, [(barrier, i) for i in range(2)], 2))
        assert len({pid for pid, i in results}) == 2


def test_parallel(tmp_path, monkeypatch):
    a = Pool("a", {"1": b"foo", "2": b"bar"}, {"1": 0, "2": 1}, {}, "a")
    b = replace(a, task="b", digest="b")
    pools = [a, b]
    vectors = tmp_path / "v.npy"
    np.save(vectors, np.zeros((2, 384)))
    monkeypatch.setattr(run, "load", lambda *_: pools)
    monkeypatch.setattr(run, "embeddings", lambda *_: dict(a=vectors, b=vectors))
    for n in [1, 2]:
        run.execute(tmp_path, tmp_path / str(n), 2025, n)
        pools.reverse()
    for p in pools:
        name = p.task + ".json"
        assert (tmp_path / "1" / name).read_bytes() == (tmp_path / "2" / name).read_bytes()
        data = json.loads((tmp_path / "1" / name).read_text())
        assert len(data["rows"]) == 901
        assert {r["candidate_size"] for r in data["rows"]} == {None, "all"}
        data["rows"][0] = data["rows"][1]
        with pytest.raises(ValueError):
            validate(data)
    saved = tmp_path / "2/a.json"
    timestamp = saved.stat().st_mtime_ns
    (tmp_path / "2/b.json").write_text("{}")

    def fail(*args):
        raise RuntimeError("interrupted")

    original = run.run_task
    monkeypatch.setattr(run, "run_task", fail)
    with pytest.raises(RuntimeError):
        run.execute(tmp_path, tmp_path / "2", 2025, 1)
    monkeypatch.setattr(run, "run_task", original)
    run.execute(tmp_path, tmp_path / "2", 2025, 1)
    assert timestamp == saved.stat().st_mtime_ns
