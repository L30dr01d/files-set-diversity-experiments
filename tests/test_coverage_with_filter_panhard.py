import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from experiment_runner import coverage_with_filter_panhard as coverage
from experiment_runner import instrumented_analyzers as llvm
from experiment_runner.config import Experiment
from panhard_filter import FilterResult
from panhard_filter.filter import FilterStep


def test_profiles_each_exact_subset_for_both_analyzers(tmp_path, monkeypatch):
    from experiment_runner import coverage_with_filter_panhard as module

    datasets = ("larger", "smaller", "timeout")
    experiment = Experiment("sweep", "coverage_with_filter_panhard", "Sweep", datasets, ())
    for dataset, size in zip(datasets, (4, 3, 2)):
        directory = tmp_path / "datasets" / dataset
        directory.mkdir(parents=True)
        for i in range(size):
            (directory / f"{i}.sv").touch()

    expected = []

    def filter_trace(paths, ranking, **kwargs):
        assert ranking == "rni"
        if paths[0].parent.name == "timeout":
            return None
        steps = [
            FilterStep(count, float(count), tuple(paths[:count]), 0.25)
            for count in range(len(paths), 1, -1)
        ]
        expected.extend(
            (tool, step.remaining)
            for step in steps
            for tool in ("iverilog", "verilator")
        )
        return FilterResult(list(steps[-1].remaining), steps, 2)

    calls = []
    directories = set()

    def profile(analyzer, sources, profile_dir, timeout):
        calls.append((analyzer, tuple(sources)))
        assert profile_dir not in directories
        directories.add(profile_dir)
        if analyzer == "verilator":
            return {"line": 98.7, "mcdc": 1.2}
        return {"line": 20.5 + len(sources), "mcdc": 3.75}

    monkeypatch.setattr(module, "timed_panhard_filter", filter_trace)
    output = tmp_path / "output"
    result = module.run_coverage_with_filter_panhard(
        experiment, tmp_path, ranking="rni", output_dir=output, run_set=profile
    )
    assert calls == expected
    assert len(calls) == 10
    assert result["larger"]["steps"][-1]["coverage"]["iverilog"] == {"line": 22.5, "mcdc": 3.75}
    assert result["smaller"]["steps"][-1]["coverage"]["iverilog"]["line"] == 22.5
    assert result["larger"]["steps"][-1]["coverage"]["verilator"] == {"line": 98.7, "mcdc": 1.2}
    assert result["timeout"]["steps"] is None
    assert (output / "sweep.png").stat().st_size
    assert (output / "sweep.svg").stat().st_size

    import matplotlib.pyplot as plt

    fig = module.plot_panhard_coverage(result, experiment)
    try:
        assert [axis.get_title() for axis in fig.axes[::5]] == list(datasets)
        assert len(fig.axes) == 15
        assert fig.axes[0].get_shared_x_axes().joined(fig.axes[0], fig.axes[4])
        assert not fig.axes[0].get_shared_x_axes().joined(fig.axes[0], fig.axes[5])
        assert [len(series) for series in fig.axes[3].containers] == [3]
        assert [len(series) for series in fig.axes[7].containers] == [2]
        assert all(axis.lines[-1].get_xdata()[0] == 3 for axis in fig.axes[:5])
        assert any("timeout" in label.get_text().lower() for label in fig.axes[10].texts)
    finally:
        plt.close(fig)


def test_two_file_dataset_shows_diversity_and_residual():
    import matplotlib.pyplot as plt

    from experiment_runner.coverage_with_filter_panhard import plot_panhard_coverage

    experiment = Experiment("two", "coverage_with_filter_panhard", "Two files", ("data",), ())
    step = {
        "remaining_count": 2,
        "score": 3.0,
        "residual": -0.5,
        "coverage": {
            "iverilog": {"line": 50, "mcdc": 25},
            "verilator": {"line": 75, "mcdc": 50},
        },
    }
    fig = plot_panhard_coverage({"data": {"stop_count": 2, "steps": [step]}}, experiment)
    try:
        assert 75 <= fig.axes[1].get_ylim()[1] < 100
        assert 50 <= fig.axes[3].get_ylim()[1] < fig.axes[1].get_ylim()[1]
        lines = {line.get_label(): line for line in fig.axes[0].lines}
        assert list(lines["Residual"].get_ydata()) == [-0.5]
        assert lines["Residual"].get_linestyle() == "--"
        assert list(lines["Maximum Panhard + residual"].get_xdata()) == [2, 2]
        assert "first panhard decrease" not in lines
    finally:
        plt.close(fig)


@pytest.fixture
def trace(tmp_path, monkeypatch):
    directory = tmp_path / "datasets" / "data"
    directory.mkdir(parents=True)
    paths = [directory / f"{name}.sv" for name in "abcd"]
    for source in paths:
        source.touch()
    a, b, c, d = paths
    steps = [
        FilterStep(len(subset), float(len(subset)), subset, 0.25)
        for subset in [(a, b, c, d), (a, c, d), (c, d)]
    ]
    result = FilterResult([a, c, d], steps, 3)
    monkeypatch.setattr(coverage, "timed_panhard_filter", lambda *args, **kwargs: result)
    return paths


def run_trace(tmp_path):
    experiment = Experiment("sweep", "coverage_with_filter_panhard", "Sweep", ("data",), ())
    return coverage.run_coverage_with_filter_panhard(
        experiment, tmp_path, ranking="rni", output_dir=tmp_path / "output", render=False,
    )["data"]


@pytest.fixture
def fake_images(monkeypatch):
    monkeypatch.setattr(
        llvm, "_analyzer_images", lambda tool: (Path(tool), {tool: Path(tool)})
    )


def test_profiles_once_and_merges_independent_subsets(tmp_path, monkeypatch, trace, fake_images):
    a, b, c, d = trace
    calls = {"iverilog": [], "verilator": []}
    reports = {"iverilog": [], "verilator": []}
    prepared = {}
    directories = set()

    def profile(tool, source, directory, executable, *, timeout):
        assert timeout == 120
        calls[tool].append(source)
        for stem in ("first", "second"):
            (directory / f"{stem}.profraw").write_text(f"{tool}/{source.name}")
        return True

    def merge(raws, directory):
        assert [p.name for p in raws] == ["first.profraw", "second.profraw"]
        output = directory / "merged.profdata"
        output.touch()
        prepared[raws[0].read_text()] = output
        return output

    def summary(images, profiles, directory):
        assert directory.is_dir() and directory not in directories
        directories.add(directory)
        assert all(path.exists() for path in profiles)
        reports[images[0].name].append(profiles)
        return {"line": len(profiles), "mcdc": 0}

    monkeypatch.setattr(llvm, "_profile_source", profile)
    monkeypatch.setattr(llvm, "_merge_profiles", merge)
    monkeypatch.setattr(llvm, "_summary", summary)
    result = run_trace(tmp_path)
    assert result["stop_count"] == 3
    for tool, profiled in calls.items():
        assert profiled == [a, b, c, d]
        pa, pb, pc, pd = [prepared[f"{tool}/{path.name}"] for path in trace]
        inputs = reports[tool]
        assert inputs == [[pa, pb, pc, pd], [pa, pc, pd], [pc, pd]]
        assert [s["coverage"][tool]["line"] for s in result["steps"]] == [4, 3, 2]
    assert not any(p.exists() for p in [*prepared.values(), *directories])


def test_timeout_discards_partial_raws(tmp_path, monkeypatch, fake_images, capsys):
    a, b = tmp_path / "a.sv", tmp_path / "b.sv"
    inputs = []

    def profile(tool, source, directory, executable, *, timeout):
        (directory / f"{source.stem}.profraw").touch()
        return source == a

    def merge(raws, directory):
        assert [path.name for path in raws] == ["a.profraw"]
        return directory / "merged.profdata"

    def summary(images, paths, directory):
        inputs.append(paths)
        return {"line": 0, "mcdc": 0}

    monkeypatch.setattr(llvm, "_profile_source", profile)
    monkeypatch.setattr(llvm, "_merge_profiles", merge)
    monkeypatch.setattr(llvm, "_summary", summary)
    profiles = llvm.prepare_profiles("iverilog", [a, b], tmp_path, 120)
    assert profiles[b] is None
    assert not list(tmp_path.rglob("b.profraw"))
    pa = profiles[a]
    llvm.summarize_profiles("iverilog", [a, b], profiles, tmp_path / "both")
    llvm.summarize_profiles("iverilog", [b], profiles, tmp_path / "only")
    assert inputs == [[pa], []]
    assert capsys.readouterr().err.count("warning: iverilog b.sv timed out after 120s") == 1


def test_completed_without_raw_fails(tmp_path, monkeypatch, fake_images):
    a = tmp_path / "a.sv"
    monkeypatch.setattr(llvm, "_profile_source", lambda *args, **kwargs: True)
    with pytest.raises(RuntimeError, match="no profile"):
        llvm.prepare_profiles("iverilog", [a], tmp_path, 120)


def test_llvm_failure_cleans_profiles(tmp_path, monkeypatch, trace, fake_images):
    outputs = []

    def profile(tool, source, directory, executable, *, timeout):
        (directory / "source.profraw").touch()
        return True

    def fail_subset_merge(command, *, check):
        assert command[:3] == ["llvm-profdata", "merge", "-sparse"]
        assert check
        output = Path(command[-1])
        output.touch()
        outputs.append(output)
        if ".profdata" in Path(command[command.index("-f") + 1]).read_text():
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(llvm, "_profile_source", profile)
    monkeypatch.setattr(subprocess, "run", fail_subset_merge)
    with pytest.raises(subprocess.CalledProcessError):
        run_trace(tmp_path)
    assert outputs and all(not path.parent.exists() for path in outputs)


def test_missing_trace_skips_analyzers(tmp_path, monkeypatch, trace):
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected analyzer setup")

    monkeypatch.setattr(coverage, "timed_panhard_filter", lambda *args, **kwargs: None)
    monkeypatch.setattr(llvm, "ensure_analyzers", unexpected)
    monkeypatch.setattr(llvm, "_analyzer_images", unexpected)
    assert run_trace(tmp_path) == {"steps": None, "stop_count": None}


def require_tools(*tools):
    for tool in tools:
        if not shutil.which(tool):
            pytest.skip(f"{tool} unavailable")


@pytest.mark.skipif(sys.platform != "linux", reason="requires instrumented Linux analyzers")
def test_llvm_direct_merge_equivalence(tmp_path):
    from panhard_filter import filter_paths

    require_tools("llvm-profdata", "llvm-cov", "jq", "bash", "bc", "xz")
    prefix = Path("output/analyzer-prefix") / f"{llvm.IVERILOG_REVISION}-{llvm.VERILATOR_REVISION}"
    if not (prefix / ".complete").is_file() or not llvm._install_ready(prefix):
        pytest.skip("instrumented analyzers unavailable")
    sources = []
    for index, expression in enumerate(["a", "a && b", "a ^ b", "a ? b : 0"]):
        source = tmp_path / f"input{index}.sv"
        source.write_text(f"module top(input a, b, output y); assign y = {expression}; endmodule\n")
        sources.append(source)
    trace = filter_paths(sources, ranking="rni", dont_stop=True)
    for tool in ("iverilog", "verilator"):
        profiles = llvm.prepare_profiles(tool, sources, tmp_path / tool, 120)
        assert all(profiles.values())
        for index, step in enumerate(trace.steps):
            subset = step.remaining
            directory = tmp_path / tool / str(index)
            cached = llvm.summarize_profiles(tool, subset, profiles, directory)
            reference_dir = directory / "reference"
            assert cached == llvm.default_run_set(tool, subset, reference_dir, 120)


def test_mcdc_cross_profile(tmp_path, monkeypatch):
    require_tools("clang", "llvm-profdata", "llvm-cov", "jq")
    source = tmp_path / "decision.c"
    source.write_text(
        "int main(int argc, char **argv) {\n"
        "  int a = argv[1][0] == '1', b = argv[1][1] == '1';\n"
        "  if (a && b) return 0;\n"
        "  return 0;\n}\n"
    )
    image = tmp_path / "decision"
    build = subprocess.run(
        ["clang", *llvm._COVERAGE_FLAGS.split(), source, "-o", image], capture_output=True,
    )
    if build.returncode and b"unknown argument" in build.stderr and b"fcoverage-mcdc" in build.stderr:
        pytest.skip("clang lacks MC/DC instrumentation")
    build.check_returncode()

    def profile(tool, path, directory, executable, *, timeout):
        return llvm._run_analyzer([str(executable), path.name], directory, timeout=timeout)

    monkeypatch.setattr(llvm, "_analyzer_images", lambda tool: (image, {"decision": image}))
    monkeypatch.setattr(llvm, "_profile_source", profile)
    paths = [tmp_path / pair for pair in ("01", "10", "11")]
    profiles = llvm.prepare_profiles("decision", paths, tmp_path / "profiles", 120)
    for path in paths:
        individual = llvm.summarize_profiles("decision", [path], profiles, path)
        assert individual["mcdc"] < 100
    combined = llvm.summarize_profiles("decision", paths, profiles, tmp_path / "combined")
    assert combined["mcdc"] == 100
