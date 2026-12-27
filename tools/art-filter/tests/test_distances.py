import lzma

import numpy as np
import pytest
from art_filter.cli import main
from art_filter.distances import prepare


def test_metrics():
    data = {"a": b"a b c", "b": b"a b d", "c": b"", "d": b"x"}
    d = prepare(data, "word_2gram")
    assert d("a", "b") == pytest.approx(0.5)
    assert d("c", "d") == 0 and d("a", "c") == 1
    assert (
        prepare(data, "sbert", vectors=dict(a=np.array([1, 0]), b=np.array([-1, 0])))("a", "b") == 2
    )
    assert prepare(dict(a="ééé".encode(), b="éé".encode()), "char_2gram")("a", "b") == 0
    data["a"] = b"\xff"
    with pytest.raises(UnicodeError):
        prepare(data, "char_2gram")
    c = lambda x: len(lzma.compress(x))
    x, y = data["a"], data["b"]
    assert prepare(data, "ncd")("a", "b") == (c(x + y) - min(c(x), c(y))) / max(c(x), c(y))


def test_cli(tmp_path, capsys):
    folder = tmp_path / "files"
    folder.mkdir()
    for name in "ab":
        (folder / name).write_bytes(b"same")
    labels = tmp_path / "ratios.json"
    labels.write_text('{"a":1,"b":0}')
    assert main([str(folder), "--distance", "ncd", "--seed", "42"]) == 0
    assert sorted(capsys.readouterr().out.splitlines()) == ["a", "b"]
    main(
        [
            str(folder),
            "--distance",
            "word_2gram",
            "--references",
            "selective",
            "--labels",
            str(labels),
            "--candidate-size",
            "all",
            "--limit",
            "1",
        ]
    )
    assert len(capsys.readouterr().out.splitlines()) == 1
    assert (folder / "a").read_bytes() == b"same"
