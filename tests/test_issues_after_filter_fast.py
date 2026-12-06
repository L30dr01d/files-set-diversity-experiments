from experiment_runner.issues_after_filter_fast import matched_ids


def test_counts_every_known_match():
    text = "a.sv:1: syntax error\na.sv:2: unknown diagnostic\na.sv:3: syntax error"
    assert matched_ids("iverilog", text) == ["icarus_syntax_error"] * 2
    assert matched_ids("verilator", text) == []


def test_worker_draws_and_figure(tmp_path, monkeypatch):
    from experiment_runner import issues_after_filter_fast as module
    from experiment_runner.config import Experiment, execution_plan
    from experiment_runner.plotly_figures import build_figure
    from experiment_runner.results import validate_payload

    dataset = tmp_path / "datasets" / "sv"
    dataset.mkdir(parents=True)
    for name in ("a,1.sv", "b.sv"):
        (dataset / name).write_text("module m; endmodule")
    (dataset / "README.md").write_text("metadata")
    calls = []
    budgets = []
    def collect(tool, path, directory):
        calls.append((tool, path.name))
        hits = directory / "hits.txt"
        # Icarus has no MC/DC target; Verilator's only MC/DC hit is in file two.
        hits.write_text("L1\n" if path.name != "b.sv" else ("M1\n" if tool == "verilator" else ""))
        msg = (f"{path}:1: syntax error" if tool == "iverilog"
               else f"%Error-UNSUPPORTED: {path}:1:2: Unsupported: trireg")
        extra = ""
        if tool == "iverilog" and path.name == "b.sv":
            extra = f"\n{path}:2: Errors in port declarations."
        (directory / "diagnostics.txt").write_text(msg + "\n" + msg + extra)
        return hits

    def reduce(paths, algorithm, percent):
        assert [p.name for p in paths] == ["a,1.sv", "b.sv"]
        budgets.append((algorithm, percent))
        return ["a,1.sv"]

    def adequate(suite, whitebox):
        return [i for i, row in enumerate(whitebox.read_text().splitlines(), 1) if row]

    monkeypatch.setattr("experiment_runner.coverage_with_filter.call_timed",
                        lambda fn, args, **kwargs: fn(*args))
    exp = execution_plan(Experiment("test", "issues_after_filter_fast", "Test", ("sv",), ()))
    data = module.run_issues_after_filter_fast(exp, tmp_path, output_dir=tmp_path / "out",
                                               run_file=collect, reduce_fn=reduce, adequate_fn=adequate)
    assert len(calls) == len(set(calls)) == 4
    assert budgets == [("FAST++", p) for _ in range(10) for p in (75, 50)]
    for tool, draws in data.items():
        assert len(draws) == 10
        for draw in draws:
            assert draw["Original"] == (dict(files=2, total=5, unique=2) if tool == "iverilog"
                                        else dict(files=2, total=4, unique=1))
            assert draw["25%"] == dict(files=0, total=0, unique=0)
            assert draw["50%"] == draw["Line adequate"] == dict(files=1, total=2, unique=1)
            assert draw["MC/DC adequate"] == (dict(files=0, total=0, unique=0)
                                              if tool == "iverilog" else draw["50%"])
    validate_payload(exp, "coverage", data)
    figure = build_figure(exp, {("sv", "coverage"): data})
    assert len({trace.xaxis for trace in figure.data}) == 8
    assert len(figure.data) == 48
    assert figure.data[-6].y[0] == [100] * 10
    assert figure.data[-4].y[0] == [50] * 10
    assert all(len(trace.y[0]) == 10 for trace in figure.data)

    import copy
    legacy = copy.deepcopy(data)
    for draws in legacy.values():
        for draw in draws:
            del draw["25%"], draw["75%"]
    validate_payload(exp, "coverage", legacy)
    old = build_figure(exp, {("sv", "coverage"): legacy})
    assert old.data[0].y[0] == [9] * 10
    assert not old.data[1].y
    for draws in data.values():
        for draw in draws:
            for counts in draw.values():
                counts["total"] = 500
    large = build_figure(exp, {("sv", "coverage"): data})
    assert large.layout.yaxis.dtick is None


def test_nonzero_analyzer_keeps_both_output_streams(tmp_path):
    import sys
    from experiment_runner.instrumented_analyzers import _run_analyzer

    command = [sys.executable, "-c",
               "import sys; print('first', flush=True); print('second', file=sys.stderr); sys.exit(1)"]
    diagnostics = tmp_path / "diagnostics.txt"
    with diagnostics.open("wb") as output:
        assert _run_analyzer(command, tmp_path, output=output)
    assert diagnostics.read_text().splitlines() == ["first", "second"]


def test_singleton_budget_and_adequacy(tmp_path, monkeypatch):
    from experiment_runner import issues_after_filter_fast as module
    from experiment_runner.config import Experiment

    dataset = tmp_path / "datasets" / "sv"
    dataset.mkdir(parents=True)
    (dataset / "one.sv").write_text("module one; endmodule")
    def collect(tool, path, directory):
        hits = directory / "hits.txt"
        hits.write_text("L1\n")
        (directory / "diagnostics.txt").write_text("")
        return hits

    monkeypatch.setattr("experiment_runner.coverage_with_filter.call_timed",
                        lambda fn, args, **kwargs: fn(*args))
    experiment = Experiment("test", "issues_after_filter_fast", "Test", ("sv",), ())
    data = module.run_issues_after_filter_fast(experiment, tmp_path, output_dir=tmp_path / "out",
                                               run_file=collect)
    for draws in data.values():
        for draw in draws:
            assert draw["Original"] == draw["Line adequate"] == dict(files=1, total=0, unique=0)
            assert draw["50%"] == draw["MC/DC adequate"] == dict(files=0, total=0, unique=0)
