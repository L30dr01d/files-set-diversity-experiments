import math
import subprocess
from contextlib import contextmanager

import pytest

from experiment_runner.t5 import trial


@pytest.fixture
def paths(tmp_path):
    files = []
    for name, value in zip(
        ["a.text", "b.jpg", "first match.txt", "middle.JPG", "last.pdf"],
        [0, 255, 0, 255, 0],
    ):
        path = tmp_path / name
        path.write_bytes(bytes([value]) * 128)
        files.append(path)
    return files


@pytest.mark.parametrize("method", ["lzjd", "mlzjd1", "mlzjd2", "levassor"])
def test_parallel_trial(paths, tmp_path, method, monkeypatch):
    serial = trial.classify(paths, 2, method, 1, tmp_path)
    if method == "levassor":
        # Deliver completed results in reverse order, even on a single-core machine.
        monkeypatch.setattr(trial, "as_completed", lambda futures: reversed(list(futures)))
        ticks = iter([1, 4, 6, 12])
        events = []
        prepare, executor = trial.levassor.prepare_file, trial.ProcessPoolExecutor

        def clock():
            events.append("clock")
            return next(ticks)

        def observed_prepare(path):
            events.append(path)
            return prepare(path)

        @contextmanager
        def observed_pool(*args, **kwargs):
            events.append("start")
            with executor(*args, **kwargs) as pool:
                yield pool
            events.append("joined")

        monkeypatch.setattr(trial, "perf_counter", clock)
        monkeypatch.setattr(trial.levassor, "prepare_file", observed_prepare)
        monkeypatch.setattr(trial, "ProcessPoolExecutor", observed_pool)
    parallel = trial.classify(paths, 2, method, 2, tmp_path)
    assert serial["predictions"] == parallel["predictions"]
    assert parallel["comparisons"] == 2 * 3
    assert parallel["predictions"][0]["reference"] == 0
    assert len(parallel["predictions"]) == 2
    assert parallel["correct"] == 2
    for i, label in enumerate(["txt", "jpg"]):
        row = parallel["predictions"][i]
        assert row["query"] == row["reference"] == i
        assert row["truth"] == row["prediction"] == label
        assert math.isfinite(row["distance"])
    assert parallel["preprocessing_s"] >= 0
    assert parallel["classification_s"] >= 0
    if method == "levassor":
        assert events == ["clock", *paths, "clock", "clock", "start", "joined", "clock"]
        assert parallel["preprocessing_s"] == 3
        assert parallel["classification_s"] == 6
    assert set(tmp_path.iterdir()) == set(paths)


def test_window_boundary(paths, tmp_path, monkeypatch):
    serial = trial.classify(paths, 2, "mlzjd1", 1, tmp_path)
    monkeypatch.setattr(trial, "WINDOW_BYTES", 1)
    windowed = trial.classify(paths, 2, "mlzjd1", 2, tmp_path)
    assert windowed["predictions"] == serial["predictions"]
    assert windowed["predictions"][0]["reference"] == 0
    assert windowed["comparisons"] == 6


@pytest.mark.parametrize(
    "method,error", [("lzjd", subprocess.CalledProcessError), ("levassor", FileNotFoundError)]
)
def test_failure_cleans_scratch(paths, tmp_path, method, error):
    paths[-1].unlink()
    with pytest.raises(error):
        trial.classify(paths, 2, method, 1, tmp_path)
    assert set(tmp_path.iterdir()) == set(paths[:-1])


@pytest.mark.parametrize(
    "output",
    [
        "nan 1 6\n0 0 0\n1 1 0",
        "1 1 5\n0 0 0\n1 1 0",
        "1 1 6\n0 0 0\n1 1 nan",
        "1 1 6\n0 0 0\n0 1 0",
        "1 1 6\n0 0 0\n1 3 0",
        "1 1 6\n0 0 0",
    ],
)
def test_bad_native_result(paths, tmp_path, monkeypatch, output):
    monkeypatch.setattr(trial, "_native", lambda *args: output)
    with pytest.raises(ValueError):
        trial.classify(paths, 2, "lzjd", 1, tmp_path)
