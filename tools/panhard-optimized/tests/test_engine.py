import subprocess
from pathlib import Path
from threading import Event

import pytest

import panhard_filter
import panhard_measure
from panhard_filter.filter import rank_set
from panhard_optimized import engine, filter_paths, score


@pytest.fixture
def paths(tmp_path):
    files = []
    for name, data in zip("dcba", [b"same" * 64, b"same" * 64, bytes(range(256)), b""]):
        path = tmp_path / name
        path.write_bytes(data)
        files.append(path.resolve())
    (tmp_path / "ignored").mkdir()
    return files


@pytest.mark.parametrize("ranking", ["dpi", "rni"])
@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("dont_stop", [False, True])
def test_reference_compatibility(paths, tmp_path, ranking, workers, dont_stop):
    assert score(tmp_path, workers=workers) == panhard_measure.score(tmp_path)
    calls = []
    result = filter_paths(
        paths, workers=workers, ranking=ranking, seed=0, dont_stop=dont_stop,
        on_step=lambda step, ms: calls.append((step, ms)),
    )
    assert result == panhard_filter.filter_paths(paths, ranking=ranking, seed=0, dont_stop=dont_stop)
    assert [step for step, _ in calls] == result.steps
    assert all(isinstance(ms, int) and ms >= 0 for _, ms in calls)


@pytest.mark.parametrize("ranking", ["dpi", "rni"])
def test_every_candidate(paths, ranking):
    inputs = engine._load(paths)
    total = engine._size(item.data for item in inputs)
    step, candidates = engine._evaluate(inputs, total, None)
    ranked = [(getattr(candidate, ranking), candidate.path) for candidate in candidates]
    assert (step.score, step.residual, ranked) == rank_set(paths, ranking=ranking)


@pytest.fixture
def delayed_first_omission(monkeypatch):
    ready = Event()
    omit = engine._omit

    def delayed(inputs, index):
        if index == 0:
            assert ready.wait(timeout=5)
        value = omit(inputs, index)
        if index == 1:
            ready.set()
        return value

    monkeypatch.setattr(engine, "_omit", delayed)


def test_tie_after_out_of_order_completion(paths, delayed_first_omission):
    for path in paths:
        path.write_bytes(b"same")
    result = filter_paths(paths, ranking="dpi", workers=2, seed=0, dont_stop=True)
    assert result == panhard_filter.filter_paths(paths, ranking="dpi", seed=0, dont_stop=True)
    assert result.steps[1].remaining != filter_paths(paths, ranking="dpi", seed=1).steps[1].remaining


def test_candidate_order_after_out_of_order_completion(paths, delayed_first_omission):
    paths[0].write_bytes(bytes(range(128)))
    inputs = engine._load(paths)
    total = engine._size(item.data for item in inputs)
    with engine._pool(2) as pool:
        _, candidates = engine._evaluate(inputs, total, pool)
    assert candidates[0].omitted_size != candidates[1].omitted_size
    for ranking in ("dpi", "rni"):
        _, _, expected = rank_set(paths, ranking=ranking)
        assert [(getattr(c, ranking), c.path) for c in candidates] == expected


def test_one_file(tmp_path):
    (tmp_path / "only").write_bytes(b"")
    assert score(tmp_path) == panhard_measure.score(tmp_path) == 0


def test_work_counts(paths, monkeypatch):
    reads = compressions = 0
    read = Path.read_bytes
    size = engine._size

    def counted_read(path):
        nonlocal reads
        reads += 1
        return read(path)

    def counted_size(parts):
        nonlocal compressions
        compressions += 1
        return size(parts)

    monkeypatch.setattr(Path, "read_bytes", counted_read)
    monkeypatch.setattr(engine, "_size", counted_size)
    filter_paths(paths, ranking="dpi", dont_stop=True, workers=1)
    assert reads == 4
    assert compressions == 4 + 1 + 4 + 3 + 2


@pytest.mark.parametrize("parts", [[b""], [bytes(range(256)), b"abc" * 50000]])
def test_raw_size(parts):
    raw = subprocess.check_output(
        ["xz", "--format=raw", "--compress", "--stdout"], input=b"".join(parts)
    )
    assert engine._size(iter(parts)) == len(raw)


def test_worker_policy():
    assert [engine._worker_count(k) for k in (1, 3, 8)] == [1, 1, 4]


@pytest.mark.parametrize("workers", [0, -1, True, 1.5])
def test_invalid_workers(paths, tmp_path, workers):
    with pytest.raises(ValueError):
        score(tmp_path, workers=workers)
    with pytest.raises(ValueError):
        filter_paths(paths, ranking="dpi", workers=workers)


def test_scale():
    assert engine._ratio(-1, 3) == -3333333333


def test_invalid_inputs(tmp_path):
    with pytest.raises(ValueError):
        score(tmp_path)
    with pytest.raises(ValueError):
        score(tmp_path / "missing")
    with pytest.raises(ValueError):
        filter_paths([tmp_path], ranking="dpi")
    with pytest.raises(ValueError):
        filter_paths([tmp_path, tmp_path], ranking="unknown")


@pytest.mark.parametrize("dont_stop", [False, True])
def test_first_decrease_before_final_pair(paths, dont_stop):
    for path, data in zip(paths, [b"A" * 243, b"B" * 369, b"A" * 366, b"A" * 203]):
        path.write_bytes(data)
    expected = panhard_filter.filter_paths(paths, ranking="dpi", seed=0, dont_stop=dont_stop)
    assert expected.stop_count == 3
    assert expected.steps[-1].remaining_count == (2 if dont_stop else 3)
    assert filter_paths(paths, ranking="dpi", seed=0, dont_stop=dont_stop) == expected
