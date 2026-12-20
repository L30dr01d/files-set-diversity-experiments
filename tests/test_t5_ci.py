from dataclasses import replace
from pathlib import Path

from experiment_runner.config import load_config
from experiment_runner.t5.commands import jobs
from experiment_runner.t5.corpus import ZIP_SHA1

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"


def test_cache_only_the_verified_zip():
    workflow = (WORKFLOWS / "run-t5-classification.yml").read_text()
    prepare = workflow.split("\n  prepare:\n")[1].split("\n  trial:\n")[0]
    assert workflow.count("uses: actions/cache@") == 1
    cache, verify = prepare.split("      - name: Verify the original archive")
    assert "uses: actions/cache@" in cache
    assert f"key: t5-zip-{ZIP_SHA1}" in cache
    assert "path: ${{ runner.temp }}/t5/t5.zip\n" in cache
    assert "restore-keys:" not in cache
    assert "CACHE_HIT: ${{ steps.t5-zip.outputs.cache-hit }}" in verify
    assert 'if [[ "$CACHE_HIT" == true ]]; then' in verify
    assert 'SOURCE="$RUNNER_TEMP/t5/t5.zip"' in verify
    assert verify.index("fi\n") < verify.index("t5-prepare") < verify.index("actions/upload-artifact")
    assert '--source "$SOURCE" --work "$RUNNER_TEMP/t5"' in verify


def test_workflow_contract():
    workflow = (WORKFLOWS / "run-t5-classification.yml").read_text()
    parent = (WORKFLOWS / "experiments.yml").read_text()
    assert 'workflow_call:' in workflow and 'workflow_dispatch:' in workflow
    assert 'fail-fast: false' in workflow and 'timeout-minutes: 360' in workflow
    assert 'run-t5-classification.yml' in parent
    assert "deploy-pages" not in workflow
    assert "github.event_name" not in workflow
    plan, rest = workflow.split("\n  prepare:\n")
    prepare, trial = rest.split("\n  trial:\n")
    assert "t5-matrix 35_t5_classification --with-pilot" in plan
    assert "t5-prepare" not in plan
    assert "if: needs.plan.outputs.matrix" not in prepare
    assert "tests/test_t5_native.py" in prepare
    assert "t5-prepare 35_t5_classification" in prepare
    assert "name: t5-inputs" in prepare and "cells-" not in prepare
    assert "compression-level: 0" in prepare and "retention-days: 1" in prepare
    assert [line.strip() for line in prepare.splitlines() if line.strip().startswith("${{ runner.temp }}")] == [
        "${{ runner.temp }}/t5/t5.zip", "${{ runner.temp }}/t5/manifests/*.json",
    ]
    assert "needs: [plan, prepare]" in trial
    assert "fromJSON(needs.plan.outputs.matrix)" in trial
    assert trial.count("actions/download-artifact") == 1 and "name: t5-inputs" in trial
    assert "t5-trial 35_t5_classification ${{ matrix.mode == 'pilot' && '--pilot' || '' }}" in trial
    assert "name: ${{ matrix.mode }} " in trial
    assert "pattern: cells-*" in parent
    assert "path: results/**/*.json" in trial
    template = trial.split("name: ${{ matrix.mode == 'pilot' && 'pilot' || 'cells' }}-", 1)[1].splitlines()[0]
    exp = next(e for e in load_config(ROOT) if e.id == "35_t5_classification")
    enabled = replace(exp, disable_reason=None)
    names = {
        template.replace("${{ matrix.method }}", j["method"]).replace("${{ matrix.seed }}", str(j["seed"]))
        for j in jobs(enabled, pilot=False)
    }
    assert names == {
        f"35_t5_classification-{method}-{seed}"
        for method in ("lzjd", "mlzjd1", "mlzjd2", "levassor") for seed in range(10)
    }
