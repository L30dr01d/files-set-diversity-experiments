from pathlib import Path

import pytest

from experiment_runner import cli, config
from experiment_runner.bbh import report, run

ID = "36_bbh_failure_discovery"


def test_registration():
    exp = next(e for e in config.load_config(Path.cwd()) if e.id == ID)
    assert exp.options["seed"] == 2025 and exp.type in config.DEDICATED_TYPES
    assert exp.datasets == ("bbh",)
    assert cli.matrix_payload([exp]) == cli.matrix_payload([])
    with pytest.raises(config.ConfigError):
        config.parse_config(
            dict(
                experiments=[
                    dict(
                        id=ID,
                        type=exp.type,
                        title="x",
                        datasets=["bbh"],
                        tools=[],
                        options={"seed": True},
                    )
                ]
            )
        )


def test_dispatch(tmp_path, monkeypatch):
    exp = next(e for e in config.load_config(Path.cwd()) if e.id == ID)
    monkeypatch.setattr(cli, "load_config", lambda root: [exp])
    calls = []
    monkeypatch.setattr(run, "execute", lambda *args: calls.append(args))
    monkeypatch.setattr(report, "render", lambda *args: calls.append(args))
    aggregate = ["aggregate", "--results-dir", str(tmp_path), "--output-dir", str(tmp_path)]
    assert cli.main(aggregate, root=tmp_path) == 0 and not calls
    assert cli.main(["run", ID, "--workers", "0"], root=tmp_path) == 1
    for workers in (1, 2):
        assert cli.main(["run", ID, "--workers", str(workers)], root=tmp_path) == 0
        assert calls[-2][-1] == workers
        assert calls[-1][0] == tmp_path / "output" / ID / "results"
    (tmp_path / ID / "results").mkdir(parents=True)
    assert cli.main(aggregate, root=tmp_path) == 0
    assert calls[-1][-1] == 2025
