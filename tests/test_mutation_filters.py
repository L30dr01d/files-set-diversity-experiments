import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from experiment_runner import mutation_filters as filters
from experiment_runner.mutation_log import MutationLog


@pytest.fixture
def log(tmp_path):
    return MutationLog(tmp_path / "log.jsonl", "34_mutations", "filters", 0)


@pytest.fixture
def base(tmp_path):
    directory = tmp_path / "designs"
    directory.mkdir()
    files = ["a.sv", "b.sv", "c.sv", "d.sv"]
    for file in files:
        (directory / file).write_text("module m; endmodule")
    return dict(files=files, seed=0, lines=dict(zip(files, [[1], [1], [2], [1, 2]])),
                hashes={file: hashlib.sha256((directory / file).read_bytes()).hexdigest()
                        for file in files})


@pytest.mark.parametrize("ranking", ["dpi", "rni"])
@pytest.mark.parametrize("residuals, count", [
    ([0, 3, 2], 3),  # score plus residual ties at 3 and 2
    ([0, 0, 4], 2),  # peak follows first decrease
    ([4, 0, 0], 4),
])
def test_full_trace_tied_peak(base, tmp_path, log, monkeypatch, ranking, residuals, count):
    def rank(paths, *, script, ranking):
        assert ranking == expected
        i = 4 - len(paths)
        return [2, 1, 2][i], residuals[i], list(enumerate(reversed(paths)))

    expected = ranking
    monkeypatch.setattr("panhard_filter.filter.rank_set", rank)
    selected = filters.select(ranking, base, tmp_path, log)
    assert selected == base["files"][:count]
    trace = [json.loads(row) for row in log.path.read_text().splitlines()]
    steps = [row for row in trace if row["event"] == "step"]
    assert [row["removed"] for row in steps] == [None, "d.sv", "c.sv"]
    assert steps[1]["sum"] == 1 + residuals[1]


def test_random_stops_at_draw_and_checks_inputs(base, tmp_path, log):
    assert filters.select("random", base, tmp_path, log) == ["a.sv", "b.sv", "c.sv"]
    (tmp_path / "designs/a.sv").write_text("changed")
    with pytest.raises(ValueError):
        filters.select("random", base, tmp_path, log)


def test_fast_real_draws(tmp_path, log):
    pytest.importorskip("fastr")
    directory = tmp_path / "designs"
    shutil.copytree(Path("datasets/009_random_sv_150"), directory)
    files = sorted(p.name for p in directory.glob("*.sv"))
    base = dict(files=files, seed=0, lines={f: [i % 5] for i, f in enumerate(files)},
                hashes={f: hashlib.sha256((directory / f).read_bytes()).hexdigest()
                        for f in files})
    for name in ["fast", "adequate"]:
        selected = filters.select(name, base, tmp_path, log)
        assert selected == filters.select(name, base, tmp_path, log)
        if name == "fast":
            assert len(set(selected)) == 75
        else:
            assert {base["lines"][f][0] for f in selected} == set(range(5))


def test_gather(base, tmp_path, log, monkeypatch):
    base["covered"] = 20
    monkeypatch.setattr(filters, "_covered_lines", lambda work, files: 20 if "c.sv" in files else 10)
    rows = [filters.filter_row(name, base, ["a.sv", "c.sv"], seed)
            for name in filters.FILTERS for seed in range(10)]
    sets = filters.gather(base, rows[::-1], tmp_path, log)
    assert list(sets) == ["original", "dpi", "rni", "random", "fast", "adequate"]
    assert sets["original"] == base["files"]
    assert sets["dpi"] == sets["rni"] == [["a.sv", "c.sv"]] * 10
    for broken in [rows[:-1], rows + rows[:1], [dict(rows[0], seed=2), *rows[1:]]]:
        with pytest.raises(ValueError):
            filters.gather(base, broken, tmp_path, log)
    for files in [[], ["a.sv", "a.sv"], ["a.sv", "x.sv"], ["a.sv", "b.sv"]]:
        with pytest.raises(ValueError):
            row = filters.filter_row("adequate", base, files, 9)
            filters.gather(base, [*rows[:-1], row], tmp_path, log)
    base["hashes"]["a.sv"] = "changed"
    with pytest.raises(ValueError):
        filters.gather(base, rows, tmp_path, log)


def test_baseline_portable_line_hits(base, tmp_path, log, monkeypatch):
    def observe(path, executable, scratch, mutant, log):
        assert executable == tmp_path / "baseline/bin/verilator"
        (scratch / "run.profraw").write_bytes(b"raw")
        return dict(returncode=1, ids=["A", "A"], unknown=False, timeout=False, crash=False)

    def export(images, raws, scratch):
        assert images == [tmp_path / "baseline/bin/verilator_bin"]
        if scratch.parent == tmp_path and not (scratch / "run.profraw").exists():
            assert raws == [tmp_path / "profiles" / f"{f}.profdata" for f in base["files"]]
            assert all(p.read_bytes() == b"profile" for p in raws)
            summary = json.dumps({"data": [{"totals": {"lines": {"covered": 42}}}]})
            return ["sh", "-c", 'test "$1" = -summary-only && echo "$0"', summary]
        assert raws == [scratch / "run.profraw"]
        (scratch / "merged.profdata").write_bytes(b"profile")
        data = (f"SF:{tmp_path}/src/V.cpp\nDA:9,0\nDA:10,1\nend_of_record\n"
                f"SF:{tmp_path}/include/V.cpp\nDA:10,1\nend_of_record\n")
        return ["sh", "-c", 'echo "$0"', data]

    monkeypatch.setattr(filters, "observe", observe)
    monkeypatch.setattr(filters, "_export_command", export)
    paths = [tmp_path / "designs" / f for f in reversed(base["files"])]
    result = filters.baseline(paths, tmp_path, log)
    assert result["covered"] == 42
    assert result["files"] == base["files"]
    assert result["hashes"] == base["hashes"]
    assert result["observations"]["a.sv"]["ids"] == ["A", "A"]
    assert len(set(result["lines"]["a.sv"])) == 2
    assert result["lines"]["a.sv"] == result["lines"]["b.sv"]
    assert str(tmp_path) not in json.dumps(result)
    monkeypatch.setattr(filters, "_export_command", lambda *_: ["sh", "-c", 'echo "$0"', "DA:3,0"])
    with pytest.raises(RuntimeError):
        filters.baseline(paths, tmp_path, log)


def test_gather_rejects_truncated_membership(base, tmp_path, log):
    rows = [filters.filter_row(name, base, ["a.sv", "c.sv"], seed)
            for name in filters.FILTERS for seed in range(10)]
    rows[0] = filters.filter_row("dpi", base, ["a.sv", "b.sv", "c.sv"], 0)
    rows[0]["files"].remove("b.sv")
    with pytest.raises(ValueError):
        filters.gather(base, rows, tmp_path, log)


def test_partial_panhard_trace_survives_failure(base, tmp_path, log, monkeypatch):
    def rank(paths, *, script, ranking):
        if len(paths) == 2:
            raise RuntimeError("ranking failed")
        return 2, 1, list(enumerate(reversed(paths)))

    monkeypatch.setattr("panhard_filter.filter.rank_set", rank)
    with pytest.raises(RuntimeError, match="ranking failed"):
        filters.select("dpi", base, tmp_path, log)
    steps = [json.loads(row) for row in log.path.read_text().splitlines()]
    assert [(s["event"], s["count"], s["removed"]) for s in steps] == [
        ("step", 4, None), ("step", 3, "d.sv")
    ]
    assert all(s["elapsed_ms"] >= 0 for s in steps)


def test_native_baseline_and_subset_counts(tmp_path, log, monkeypatch):
    for tool in ("clang", "llvm-cov", "llvm-profdata"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} unavailable")
    image = tmp_path / "baseline/bin/verilator_bin"
    image.parent.mkdir(parents=True)
    source = tmp_path / "example.c"
    source.write_text("int main(int argc, char **argv) {\n if (argc > 1)\n  return 0;\n return 0;\n}\n")
    subprocess.run(["clang", "-fprofile-instr-generate", "-fcoverage-mapping", source, "-o", image],
                   check=True)
    paths = [tmp_path / name for name in ("a.sv", "b.sv", "c.sv")]
    for path in paths:
        path.touch()

    def observe(path, executable, scratch, mutant, log):
        args = ["x"] if path == paths[1] else []
        env = dict(os.environ, LLVM_PROFILE_FILE=str(scratch / "run.profraw"))
        subprocess.run([image, *args], env=env, check=True)
        return {}

    monkeypatch.setattr(filters, "observe", observe)
    base = filters.baseline(paths, tmp_path, log)
    assert filters._covered_lines(tmp_path, ["a.sv", "c.sv"]) == base["covered"] - 1
    assert filters._covered_lines(tmp_path, ["a.sv", "b.sv"]) == base["covered"]


@pytest.mark.parametrize("name", filters.FILTERS)
def test_filter_runs(name, base, tmp_path, log, monkeypatch):
    seen = []

    def select(name, base, work, run_log):
        seen.append(run_log.seed)
        return ["a.sv", "c.sv"]

    monkeypatch.setattr(filters, "select", select)
    rows = [filters.filter_run(name, seed, base, tmp_path, log) for seed in range(10)]
    assert [r["seed"] for r in rows] == seen == list(range(10))
    assert all(r["baseline"] == filters._digest(base) for r in rows)
    assert log.seed == 0
