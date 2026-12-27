import json
import os
import shutil
from pathlib import Path

import pytest

from experiment_runner import mutation_pipeline as pipeline
from experiment_runner.cli import main, run_mutations
from experiment_runner.config import Experiment
from experiment_runner.mutation_log import MutationLog

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
ENTRY = dict(id="34_mutations", type="mutations", title="Mutations",
             datasets=["009_random_sv_150"], tools=[])


def test_site_requires_mutations():
    caller = (WORKFLOWS / "experiments.yml").read_text()
    assert "mutations:\n    uses: ./.github/workflows/run-mutations.yml" in caller
    site = caller.split("\n  site:\n")[1].split("\n  deploy:\n")[0]
    assert "needs: [group-a, group-b, group-c, mutations, t5, bbh]" in site
    condition = next(line for line in site.splitlines() if "if:" in line)
    assert "needs.mutations.result == 'success'" in condition
    assert all(f"needs.group-{x}.outputs.planned == 'true'" in condition for x in "abc")


def test_stage_dependencies_and_artifacts():
    workflow = (WORKFLOWS / "run-mutations.yml").read_text()

    def job(name):
        return workflow.split(f"\n  {name}:\n")[1].split("\n\n")[0]

    assert "GITHUB_STEP_SUMMARY" not in workflow
    assert "needs: plan" in job("smoke")
    assert """needs.plan.outputs.filter != '{"include":[]}'""" in job("smoke")
    assert "MULL_SMOKE" in job("smoke") and "test_mutation_ci.py" in job("smoke")
    for stage, dependency in (("baseline", "smoke"), ("filter", "[plan, baseline]"),
                              ("gather", "filter"), ("prepare", "gather"),
                              ("execute", "[plan, prepare]"), ("aggregate", "execute")):
        body = job(stage)
        assert f"needs: {dependency}" in body
        assert f"mutation-stage 34_mutations {stage}" in body
        assert "*logs" in body
        if stage in ("filter", "execute"):
            assert "fail-fast: false" in body
            assert f"fromJSON(needs.plan.outputs.{stage})" in body
            assert "matrix.id" in body
    assert workflow.count("cells-") == 1
    publication = job("aggregate").split("mutation-stage 34_mutations aggregate")[1]
    assert "name: cells-34_mutations" in publication and "if:" not in publication
    assert "if-no-files-found: error" in publication
    logs = workflow.split("&logs")[1].split("\n\n")[0]
    assert "always()" in logs
    assert all(field in logs for field in ("github.job", "strategy.job-index", "github.run_attempt"))


def test_matrix_and_disabled_campaign(tmp_path, capsys):
    (tmp_path / "datasets").symlink_to(ROOT / "datasets", target_is_directory=True)
    for disabled in (False, True):
        entry = dict(ENTRY, disable_reason="paused") if disabled else ENTRY
        (tmp_path / "experiments.json").write_text(json.dumps({"experiments": [entry]}))
        for stage, count in (("filter", 50), ("execute", 100)):
            assert main(["mutation-matrix", ENTRY["id"], stage], root=tmp_path) == 0
            rows = json.loads(capsys.readouterr().out)["include"]
            assert len({row["id"] for row in rows}) == len(rows) == (0 if disabled else count)
    work = tmp_path / "work"
    assert main(["mutation-stage", ENTRY["id"], "baseline", "--work", str(work)], root=tmp_path) == 0
    assert not work.exists()


@pytest.mark.parametrize("hanging, retained", [(0, 75), (1, 76), (100, 100)])
def test_full_aggregate_and_job_log(tmp_path, monkeypatch, capsys, hanging, retained):
    names = [str(i) for i in range(150)]
    normal = dict(returncode=1, ids=[], unknown=False, timeout=False, crash=False)
    members = dict(zip(("original", *pipeline.FILTERS), [names] + [[names[:75]] * 10] * 5))
    sets = dict(members=members, observations=dict.fromkeys(names, normal))
    manifest = dict(mutants=[dict(id=str(i), normalized_id=str(i)) for i in range(100)])
    monkeypatch.setattr(pipeline, "_inputs", lambda *_: (sets, manifest))
    for index in range(100):
        observations = dict(sets["observations"])
        if index >= 100 - hanging:
            observations = dict.fromkeys(names, dict(normal, timeout=True, returncode=-9))
        else:
            observations[str(index)] = dict(normal, timeout=True, returncode=-9)
        row = dict(index=index, mutant=str(index), manifest_sha256=pipeline._digest(manifest),
                   observations=observations)
        pipeline._write(tmp_path / f"observations/{index}.json", dict(row, sha256=pipeline._digest(row)))
    log = MutationLog(tmp_path / "logs/aggregate.jsonl", "34_mutations", "aggregate", 0)
    with log.stage("aggregate"):
        result = pipeline.aggregate(tmp_path, log)
    assert result["detected"] == [[100]] + [[retained] * 10] * 5
    totals, = [r for r in map(json.loads, log.path.read_text().splitlines()) if r["event"] == "totals"]
    assert totals["all_design_timeouts"] == hanging
    assert totals["total"] == 15000
    assert totals["reasons"]["timeout"] == hanging * 150 + (100 - hanging)
    stderr = capsys.readouterr().err
    assert f"all_design_timeouts={hanging}" in stderr
    assert ("All mutants timed out on every design" in stderr) == (hanging == 100)


@pytest.mark.skipif(os.getenv("MULL_SMOKE") != "1", reason="requires Linux Mull toolchain")
def test_campaign_smoke(tmp_path, monkeypatch):
    monkeypatch.setattr("experiment_runner.mutation_observations.MUTANT_TIMEOUT_SECONDS", 5)
    fixture = tmp_path / "datasets/small"
    fixture.mkdir(parents=True)
    for path in sorted((ROOT / "datasets/009_random_sv_150").glob("*.sv"))[:4]:
        shutil.copyfile(path, fixture / path.name)
    exp = Experiment("small", "mutations", "Smoke", ("small",), ())
    payload = run_mutations(exp, tmp_path / "work", root=tmp_path)
    assert payload["files"][0] == [4] and len(payload["sampled"]) == 100
    assert payload["labels"] == list(pipeline.LABELS)
