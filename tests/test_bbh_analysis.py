import lzma
import shutil
import subprocess

import numpy as np
import pytest

from experiment_runner.bbh.analysis import compare, holm, score
from experiment_runner.bbh.baselines import tsdm


def test_area():
    assert score(list("abcd"), set("ab")) == (75.0, [0, 1, 2, 2, 2])
    assert score(list("abcd"), set()) == (None, [0, 0, 0, 0, 0])
    assert score(list("abcd"), set("abcd"))[0] == 50
    for order in ("abcd", "cdab", "acbd"):
        area, counts = score(list(order), set("ab"))
        assert area == np.trapezoid(counts) * 100 / 8
        assert 25 <= area <= 75
    with pytest.raises(ValueError):
        score(["a", "a"], set())


def test_tsdm(tmp_path):
    # Compare the two algorithms on unique minima, since Panhard randomizes ties.
    items = dict(a=b"efghij" * 30, b=b"abc" * 100, c=b"z" * 500, d=bytes(range(90)))
    order = tsdm(items)
    for n in (4, 3):
        keys = sorted(order[:n])
        sizes = {
            i: len(
                lzma.compress(
                    b"".join(items[j] for j in keys if j != i),
                    format=lzma.FORMAT_RAW,
                    filters=[dict(id=lzma.FILTER_LZMA2, preset=6)],
                )
            )
            for i in keys
        }
        assert list(sizes.values()).count(max(sizes.values())) == 1
        assert order[n - 1] == max(keys, key=sizes.get)
    assert order[:2] == sorted(order[:2])
    if (
        not all(shutil.which(x) for x in ("xz", "bc", "bash"))
        or subprocess.call(["bash", "-c", "type readarray >/dev/null"]) != 0
    ):
        pytest.skip("needs bash 4, xz, bc")
    from panhard_filter import filter_paths

    for k, v in items.items():
        (tmp_path / k).write_bytes(v)
    result = filter_paths(sorted(tmp_path.iterdir()), ranking="dpi", dont_stop=True)
    for step in result.steps:
        assert sorted(order[: step.remaining_count]) == [p.name for p in step.remaining]


def test_stats():
    assert holm([0.03, 0.01, 0.8]) == pytest.approx([0.06, 0.03, 0.8])
    rows = [
        dict(task=t, method=m, references="full", candidate_size=k, apfd=a)
        for t, a in [("a", 50), ("b", None)]
        for m, k in [("random", None), ("tsdm", None), ("ncd", "all")]
    ]
    result = compare(rows)
    assert len(result) == 9 and {r["candidate_size"] for r in result} == {"all"}
    assert result[0]["n"] == 1
    assert result[0]["p"] == 1 and result[0]["nonzero"] == 0
