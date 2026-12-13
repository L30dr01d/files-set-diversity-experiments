import os
import subprocess
import tarfile

import pytest

from experiment_runner import mutation_build as build
from experiment_runner.mutation_log import MutationLog
from experiment_runner.mutation_observations import observe


def test_positive_coverage_only():
    rows = [dict(id=str(i), hits=1) for i in range(125)]
    excluded = {"missing", "zero"}
    rows.extend([dict(id="missing", hits=None), dict(id="zero", hits=0), *rows[:8]])
    selected = build.sample(rows, 0)
    assert len({m["id"] for m in selected}) == 100
    assert not excluded.intersection(m["id"] for m in selected)
    assert build.sample(rows[::-1], 0) == selected
    assert build.sample(rows, 1) != selected
    with pytest.raises(ValueError, match="99"):
        build.sample(rows[:99] + rows[-10:], 0)


def test_rebuild_keeps_normalized_identity_and_raw_activation_id():
    def candidates(prefixes):
        rows = []
        for i in range(125):
            path = f"/tmp/{prefixes[i % 2]}/src/V3File{i}.cpp"
            row = dict(id=f"cxx_add_to_sub:{path}:3:12:3:13", file=path, hits=1)
            rows.append(build.normalize(row))
        return build.sample(rows, 0)

    first = candidates(("a", "z"))
    second = candidates(("z", "a"))
    assert [r["normalized_id"] for r in first] == [r["normalized_id"] for r in second]
    for a, b in zip(first, second, strict=True):
        assert a["file"].startswith("src/V3File")
        assert a["normalized_id"] == f"cxx_add_to_sub:{a['file']}:3:12:3:13"
        assert a["id"].startswith("cxx_add_to_sub:/tmp/") and a["id"] != b["id"]


def test_location_uses_innermost_segment_and_excludes_gaps(tmp_path):
    source = tmp_path / "V3Demo.cpp"
    segments = [[2, 1, 0, True, True, False], [2, 5, 9, True, True, False],
                [2, 8, 9, True, False, True], [3, 2, 0, False, False, False]]
    data = {"data": [{"files": [{"filename": str(source), "segments": segments}]}]}
    rows = [dict(file=str(source), line=2, column=i) for i in [3, 5, 7, 8]]
    rows.extend([dict(file=str(source), line=4, column=1),
                 dict(file="missing.cpp", line=2, column=5)])
    build.annotate(rows, data)
    assert [row.get("hits") for row in rows] == [0, 9, 9, None, None, None]


def test_disabled_drift():
    expected = dict(returncode=1, ids=["A", "B", "A"], unknown=False, timeout=False, crash=False)
    build.check_disabled("a.sv", expected, dict(expected, unknown=True, crash=True))
    for change in (dict(ids=["A", "B"]), dict(ids=["B", "A", "A"]), dict(returncode=0)):
        with pytest.raises(RuntimeError, match="a.sv"):
            build.check_disabled("a.sv", expected, dict(expected, **change))


@pytest.mark.skipif(os.getenv("MULL_SMOKE") != "1", reason="requires Linux Mull toolchain")
def test_mull_smoke(tmp_path):
    log = MutationLog(tmp_path / "smoke.jsonl", "smoke", "prepare", 0)
    design = tmp_path / "example.sv"
    design.write_text("module example; endmodule\n")
    install = tmp_path / "mutated"
    build._build(install, log)
    archive = build._archive(install)
    with tarfile.open(archive) as tar:
        tar.extractall(tmp_path / "relocated", filter="data")
    wrapper = tmp_path / "relocated/bin/verilator"
    result = observe(design, wrapper, tmp_path / "real", None, log)
    assert not any(result.values())
    binary = wrapper.with_name("verilator_bin")
    candidates = build._discover(binary, tmp_path / "real", log)
    assert any(row.get("hits") for row in candidates)

    # Reuse the actual Perl wrapper with a binary whose mutant has known behavior.
    source = tmp_path / "src/V3Probe.cpp"
    source.parent.mkdir()
    source.write_text(
        "int main(int argc, char**) {\n"
        "  if (argc > 9) return argc + 2;\n"
        "  return argc - 2;\n"
        "}\n"
    )
    subprocess.run(["clang++-18", *build.FLAGS, build.PLUGIN, str(source), "-o", str(binary)],
                   env=dict(os.environ, MULL_CONFIG=str(build.CONFIG)), check=True)
    scratch = tmp_path / "probe"
    scratch.mkdir()
    env = dict(os.environ, LLVM_PROFILE_FILE=str(scratch / "probe.profraw"))
    subprocess.run([wrapper, "--version"], env=env, check=True)
    rows = build._discover(binary, scratch, log, include_uncovered=True)
    uncovered, = [r for r in rows if r["operator"] == "cxx_add_to_sub"]
    assert uncovered["line"] == 2 and uncovered["hits"] == 0
    chosen, = [r for r in rows if r.get("hits") and r["operator"] == "cxx_sub_to_add"]
    assert subprocess.run([wrapper, "--version"], env={**env, chosen["id"]: "1"}).returncode == 4
