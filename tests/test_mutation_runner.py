import json
from pathlib import Path

import pytest

from experiment_runner import mutation_pipeline
from experiment_runner.cli import main, matrix_payload
from experiment_runner.config import ConfigError, load_config, parse_config
from experiment_runner.plotly_figures import build_figure
from experiment_runner.results import collect_cells, validate_payload

ENTRY = dict(id="34_mutations", type="mutations", title="Mutant detections",
             datasets=["009_random_sv_150"], tools=[])
FILTER_IDS = [f"{name}-{seed}" for name in ("dpi", "rni", "random", "fast", "adequate")
              for seed in range(10)]
PAYLOAD = dict(labels=["Original", "DPI", "RNI", "Pure random", "FAST 50%", "FAST line adequate"],
               files=[[150], [25]*10, [16]*10, list(range(20, 30)), [75]*10, [50]*10],
               detected=[[2], [1]*10, [1]*10, [0]*5 + [2]*5, [2]*10, [1]*10],
               sampled=[f"id-{i}" for i in range(100)])


def test_real_config():
    root = Path(__file__).resolve().parents[1]
    exp, = [e for e in load_config(root) if e.id == "34_mutations"]
    assert exp.datasets == ("009_random_sv_150",)
    assert len(list((root / "datasets" / exp.datasets[0]).glob("*.sv"))) == 150
    assert exp.options["seed"] == 0
    assert matrix_payload([exp]) == {"include": []}


@pytest.mark.parametrize("change", [dict(datasets=[]), dict(datasets=["a", "b"]),
                                    dict(tools=["a"]), dict(options={"seed": True})])
def test_bad_configuration(change):
    with pytest.raises(ConfigError):
        parse_config({"experiments": [ENTRY | change]})


@pytest.fixture
def checkout(tmp_path):
    (tmp_path / "experiments.json").write_text(json.dumps({"experiments": [ENTRY]}))
    dataset = tmp_path / "datasets" / ENTRY["datasets"][0]
    dataset.mkdir(parents=True)
    for i in range(150):
        (dataset / f"{i}.sv").touch()
    return tmp_path


def test_too_few_designs(checkout):
    for path in (checkout / "datasets").rglob("*.sv"):
        if path.name != "0.sv":
            path.unlink()
    with pytest.raises(ConfigError, match="two"):
        load_config(checkout)


def test_mutation_round_trip(checkout, monkeypatch, capsys):
    monkeypatch.setattr(mutation_pipeline, "_run",
                        lambda name, *args: PAYLOAD.copy() if name == "aggregate" else {})
    exp, = load_config(checkout)
    assert exp.options["seed"] == 0
    assert main(["run", exp.id], root=checkout) == 0
    assert not capsys.readouterr().out
    output = checkout / "output"
    work = output / exp.id
    assert {p.stem for p in (work / "logs").glob("*.jsonl")} == {
        "baseline", "gather", "prepare", "aggregate",
        *(f"filter-{job}" for job in FILTER_IDS),
        *(f"execute-{i}" for i in range(100)),
    }
    cells = collect_cells(exp, work / "results")
    assert cells == {("009_random_sv_150", "mutations"): PAYLOAD}
    fig = build_figure(exp, cells)
    assert len(fig.data) == 12
    for i, label in enumerate(PAYLOAD["labels"]):
        files, detected = fig.data[i], fig.data[i+6]
        assert files.type == detected.type == "box"
        assert files.x == detected.x == (label,)
        assert files.marker.color == detected.marker.color
        for trace, key in [(files, "files"), (detected, "detected")]:
            values = PAYLOAD[key][i]
            assert trace.lowerfence == (min(values),)
            assert trace.upperfence == (max(values),)
    assert fig.data[0].marker.color == "#7f7f7f"
    assert fig.data[2].marker.color == "#636efa"
    assert fig.data[5].marker.color == "#00cc96"
    assert fig.data[3].median == (24.5,)
    assert fig.data[9].median == (1,)
    assert len(fig.layout.updatemenus) == 2
    for menu, axis, upper, bounds in zip(fig.layout.updatemenus, ("yaxis", "yaxis2"),
                                         (150, 100), ((16, 150), (0, 2)), strict=True):
        assert fig.layout[axis].range == (0, upper)
        assert menu.active == 1
        fit, reset = menu.buttons
        assert (fit.label, reset.label) == ("Fit to data", "Fit to scale")
        assert fit.method == reset.method == "relayout"
        assert reset.args[0] == {axis + ".range": [0, upper]}
        low, high = fit.args[0][axis + ".range"]
        assert low < bounds[0] <= bounds[1] < high
        assert high - low < upper
    for suffix in ("html", "svg"):
        assert "FAST line adequate" in (output / f"{exp.id}.{suffix}").read_text()


@pytest.mark.parametrize("stage,ids", [("filter", FILTER_IDS),
                                       ("execute", list(map(str, range(100))))])
def test_mutation_matrix(checkout, capsys, stage, ids):
    assert main(["mutation-matrix", ENTRY["id"], stage], root=checkout) == 0
    assert json.loads(capsys.readouterr().out) == {"include": [{"id": job} for job in ids]}


def test_failed_retry_removes_cell(checkout, monkeypatch):
    work = checkout / "work"
    args = ["mutation-stage", ENTRY["id"], "aggregate", "--work", str(work)]
    monkeypatch.setattr(mutation_pipeline, "_run", lambda *args: PAYLOAD.copy())
    assert main(args, root=checkout) == 0
    cell = work / "results/34_mutations/34_mutations.0.json"
    assert json.loads(cell.read_text())["payload"] == PAYLOAD
    monkeypatch.setattr(mutation_pipeline, "_run", lambda *args: dict(PAYLOAD, sampled=[]))
    assert main(args, root=checkout) == 1
    assert not cell.exists()
    assert main(["aggregate", "--results-dir", str(work / "results"),
                 "--output-dir", str(work / "plots")], root=checkout) == 1


@pytest.mark.parametrize("payload", [
    None, {}, dict(PAYLOAD, detected=[2, 3, 0, 0, 1, 1]),
    *(dict(PAYLOAD, detected=[[2], bad, *PAYLOAD["detected"][2:]])
      for bad in ([1]*9, [1]*9 + [3], [True]*10)),
    dict(PAYLOAD, detected=[[101], *PAYLOAD["detected"][1:]]),
    dict(PAYLOAD, files=[[149], *PAYLOAD["files"][1:]]),
    dict(PAYLOAD, files=[[150], [151]*10, *PAYLOAD["files"][2:]]),
    dict(PAYLOAD, files=[*PAYLOAD["files"][:4], [74]*10, [50]*10]),
    dict(PAYLOAD, labels=["Original"] * 6),
    dict(PAYLOAD, sampled=["same"] * 100), dict(PAYLOAD, sampled=PAYLOAD["sampled"][:-1]),
])
def test_invalid_cell(payload):
    exp, = parse_config({"experiments": [ENTRY]})
    with pytest.raises(ValueError):
        validate_payload(exp, "mutations", payload)


@pytest.mark.parametrize("seed", [-1, 2**32])
def test_mutation_seed_out_of_range(seed):
    with pytest.raises(ConfigError, match="seed"):
        parse_config({"experiments": [dict(ENTRY, options={"seed": seed})]})


def test_maximum_mutation_seed():
    exp, = parse_config({"experiments": [dict(ENTRY, options={"seed": 2**32 - 1})]})
    assert exp.options["seed"] == 2**32 - 1


def test_mutation_heatmap():
    exp, = parse_config({"experiments": [ENTRY]})
    designs = [f"{i}.sv" for i in range(150)]
    outcomes = [["Unchanged"] * 150 for _ in range(100)]
    outcomes[0][7] = "Crash"
    outcomes[28][3] = "Output limit"
    outcomes[28][7] = "Timeout"
    payload = dict(PAYLOAD, designs=designs, outcomes=outcomes)
    validate_payload(exp, "mutations", payload)
    fig = build_figure(exp, {(exp.datasets[0], "mutations"): payload})
    heat = fig.data[-1]
    assert heat.type == "heatmap"
    assert heat.x[:2] == ("7.sv", "3.sv")
    assert fig.layout.yaxis3.ticktext[:2] == ("M28 · 2", "M0 · 1")
    assert list(heat.text[0][:2]) == ["Timeout", "Output limit"]
    assert list(heat.text[1][:2]) == ["Crash", "Unchanged"]
    assert fig.layout.yaxis3.range == (1.5, -0.5)
    assert fig.layout.updatemenus[-1].buttons[1].args[0]["yaxis3.range"] == [99.5, -0.5]
    for bad in (dict(designs=designs[:-1]), dict(outcomes=outcomes[:-1]),
                dict(outcomes=[["Unchanged"] * 150] * 100)):
        with pytest.raises(ValueError, match="heatmap"):
            validate_payload(exp, "mutations", dict(payload, **bad))
