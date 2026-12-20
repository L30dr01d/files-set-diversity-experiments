import json
import tarfile
from pathlib import Path

import pytest

from experiment_runner import mutation_pipeline as pipeline
from experiment_runner.config import Experiment
from experiment_runner.mutation_build import _digest
from experiment_runner.mutation_filters import FILTERS, _hashes


def observation(*ids, **flags):
    return dict(dict(returncode=1, ids=list(ids), crash=False, unknown=False, timeout=False), **flags)


def test_per_design_swaps():
    sets = ["ABC", "A", "B", "C", "AB", "A"]
    base = {name: observation(name) for name in "ABC"}
    rows = [dict(base, A=observation("x", crash=True)), dict(base, B=observation(timeout=True, returncode=-9))]
    rows += [base] * 98
    counts = [0] * 6
    for row in rows:
        changed = pipeline.differences(base, row)
        pipeline._count_detections(counts, list(map(set, sets)), changed)
    assert counts == [2, 1, 1, 0, 2, 1]
    swapped = dict(base, A=base["B"], B=base["A"])
    assert pipeline.differences(base, swapped) == {"A": ["ids"], "B": ["ids"]}


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = Path("datasets/demo")
    folder.mkdir(parents=True)
    names = [f"{letter}.sv" for letter in "ABCD"]
    for name in names:
        (folder / name).write_text(name)
    work = tmp_path / "work"
    exp = Experiment("demo", "mutations", "demo", ("demo",), ())

    def stage(name, job=""):
        pipeline.stage(name, exp, work, job)

    def baseline(paths, work, log):
        return dict(seed=0, files=names, hashes=_hashes(paths),
                    observations={name: observation(name) for name in names},
                    lines={name: [0] for name in names}, covered=1)

    def prepare(base, work, log):
        binary = work / "bin/verilator_bin"
        binary.parent.mkdir()
        binary.write_bytes(b"binary")
        binary.with_name("verilator").touch()
        with tarfile.open(work / "build.tar", "w") as archive:
            archive.add(binary.parent, "bin")
        mutants = [dict(id=f"cxx_{i}", normalized_id=f"normalized_{i}", hits=1,
                        file="src/V3Test.cpp", line=10, column=3)
                   for i in range(100)]
        return dict(mutants=mutants, binary_sha256=_digest(binary),
                    build_sha256=_digest(work / "build.tar"))

    def observe(path, executable, scratch, mutant, log):
        assert executable.exists()
        (scratch / "run.profraw").touch()
        if mutant == "cxx_0" and path.name in names[:2]:
            return observation("new", timeout=True, unknown=True, returncode=-9)
        if mutant == "cxx_1" and path.name == "D.sv":
            return observation(path.name, returncode=0)
        if mutant == "cxx_2":
            return observation(path.name, unknown=True, crash=True)
        return observation(path.name)

    monkeypatch.setattr(pipeline, "build_baseline", lambda work, log: None)
    monkeypatch.setattr(pipeline, "baseline", baseline)
    monkeypatch.setattr("experiment_runner.mutation_filters._covered_lines", lambda *_: 1)
    monkeypatch.setattr(pipeline, "prepare", prepare)
    monkeypatch.setattr("experiment_runner.mutation_filters.select",
                        lambda name, base, work, log: names[:2] if name != "random" or log.seed < 5 else names)
    monkeypatch.setattr(pipeline, "observe", observe)
    stage("baseline")
    for name in FILTERS:
        for seed in reversed(range(10)):
            stage("filter", f"{name}-{seed}")
    stage("gather")
    stage("prepare")
    return work, stage


def test_stages(campaign):
    work, stage = campaign
    for i in range(100):
        stage("execute", str(i))
    stage("aggregate")
    payload = json.loads((work / "payload.json").read_text())
    assert payload["detected"] == [[2], [1]*10, [1]*10, [1]*5 + [2]*5, [1]*10, [1]*10]
    assert payload["files"] == [[4], [2]*10, [2]*10, [2]*5 + [4]*5, [2]*10, [2]*10]
    assert payload["sampled"] == [f"normalized_{i}" for i in range(100)]
    assert payload["designs"] == ["A.sv", "B.sv", "C.sv", "D.sv"]
    assert payload["outcomes"][:3] == [
        ["Timeout", "Timeout", "Unchanged", "Unchanged"],
        ["Unchanged", "Unchanged", "Unchanged", "Detected"],
        ["Unchanged"] * 4,  # Crash flag alone does not count.
    ]
    assert not list(work.rglob("*.profraw"))
    events = [json.loads(line) for line in (work / "logs/execute-0.jsonl").read_text().splitlines()]
    assert events[2]["event"] == "activating"
    assert events[2]["location"] == "src/V3Test.cpp:10:3"
    assert events[2]["mutant"] == "cxx_0"
    assert events[-2]["reasons"] == {"ids": 2, "timeout": 2}
    assert len(events[-2]["slowest"]) == 4
    logs = work / "logs"
    for index, expected in [(1, {"returncode": 1}), (2, {})]:
        events = (logs / f"execute-{index}.jsonl").read_text().splitlines()
        assert json.loads(events[-2])["reasons"] == expected
    rows = work / "observations"
    (rows / "1.json").write_bytes((rows / "0.json").read_bytes())
    with pytest.raises(ValueError):
        stage("aggregate")
    assert not (work / "payload.json").exists()
    stage("execute", "1")
    path = rows / "1.json"
    data = pipeline._read(path)
    data["observations"].pop("D.sv")
    data["sha256"] = pipeline._digest(data)
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="incomplete mutation observations"):
        stage("aggregate")
    path.unlink()
    with pytest.raises(ValueError):
        stage("aggregate")


@pytest.mark.parametrize("filename", ["build.tar", "sets.json", "manifest.json", "design"])
def test_worker_rejects_mismatch(campaign, filename):
    work, stage = campaign
    stage("execute", "0")
    path = Path("datasets/demo/A.sv") if filename == "design" else work / filename
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(ValueError):
        stage("execute", "0")
    assert not (work / "observations/0.json").exists()


@pytest.mark.parametrize("bad", [observation(123), observation(crash=1), observation(returncode=True), {}, None])
def test_bad_observations(bad):
    with pytest.raises(ValueError):
        pipeline.differences({"A": observation()}, {"A": bad})


def test_failed_rerun_invalidates_previous_campaign(campaign, monkeypatch):
    work, stage = campaign
    monkeypatch.setattr(pipeline, "CATALOG_SHA256", "bad")
    with pytest.raises(ValueError, match="catalog"):
        stage("filter", "dpi-3")
    assert not (work / "filters/dpi-3.json").exists()
    assert (work / "filters/dpi-4.json").exists()
    assert not (work / "sets.json").exists()
    assert not (work / "manifest.json").exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_invalid_filter_artifact(campaign, legacy):
    work, stage = campaign
    first = work / "filters/rni-0.json"
    second = work / "filters/rni-1.json"
    if legacy:
        first.write_text(json.dumps([json.loads(first.read_text())]))
    else:
        a, b = first.read_bytes(), second.read_bytes()
        first.write_bytes(b)
        second.write_bytes(a)
    with pytest.raises(ValueError, match="invalid filter artifact"):
        stage("gather")
