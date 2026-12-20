import itertools
import subprocess
from collections import Counter
from pathlib import Path

import pytest


def _phrases(symbols: str) -> list[str]:
    dictionary = []
    start = 0
    for end in range(1, len(symbols) + 1):
        candidate = symbols[start:end]
        if candidate not in dictionary:
            dictionary.append(candidate)
            start = end
    return dictionary


def test_native_vectors(tmp_path):
    root = Path(__file__).resolve().parents[1]
    native = root / "src/experiment_runner/t5"
    exe = tmp_path / "t5_native"
    subprocess.run(
        [
            "g++",
            "-std=c++20",
            "-O2",
            "-UNDEBUG",
            "-I",
            str(native),
            str(root / "tests/t5_native.cpp"),
            str(native / "lz.cpp"),
            "-o",
            str(exe),
        ],
        check=True,
    )
    subprocess.run([exe], check=True)

    words = [
        "".join(symbols)
        for size in range(6)
        for symbols in itertools.product("01a", repeat=size)
    ]
    cases = [
        (trim, left, right)
        for trim in range(3)
        for left, right in zip(words, reversed(words), strict=True)
    ]
    output = subprocess.run(
        [exe, "--oracle"],
        input="".join(f'{trim} "{left}" "{right}"\n' for trim, left, right in cases),
        capture_output=True,
        text=True,
        check=True,
    )
    for (trim, left, right), row in zip(cases, output.stdout.splitlines(), strict=True):
        expected_phrases = _phrases(left)
        prefixes = [phrase[:max(0, len(phrase) - trim)] for phrase in expected_phrases]
        lhs = Counter(prefixes)
        rhs = Counter(phrase[:max(0, len(phrase) - trim)] for phrase in _phrases(right))
        intersection = (lhs & rhs).total()
        union = (lhs | rhs).total()
        phrase_count, *fields = row.split()
        assert int(phrase_count) == len(expected_phrases)
        assert fields[:len(expected_phrases)] == expected_phrases
        counts = list(map(int, fields[len(expected_phrases):-3]))
        assert counts == [lhs[prefix] for prefix in prefixes]
        assert int(fields[-3]) == lhs.total()
        assert int(fields[-2]) == len(lhs)
        assert float(fields[-1]) == pytest.approx(1 - intersection / union if union else 0)
