import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / ".github" / "workflows" / "experiments.yml").read_text(encoding="utf-8")


CALLER = TEXT
TEXT += (ROOT / ".github/workflows/run-experiments.yml").read_text()


def test_workflow_uses_matrix_output_and_uploads_json_cells():
    assert "python -m experiment_runner matrix" in TEXT
    worker = (ROOT / "tools/run-measurement.sh").read_text()
    assert 'experiment_runner worker "$EXPERIMENT_ID"' in worker
    assert '--measurement-id "$MEASUREMENT_ID"' in worker
    assert "EXPERIMENT_ID: ${{ matrix.experiment_id }}" in TEXT
    assert "fromJSON(needs.matrix.outputs.matrix)" in TEXT
    assert "results/**/*.json" in TEXT
    assert "results/*.html" in TEXT
    assert "name: plot-" not in TEXT
    assert "contents: read" in TEXT
    assert "fail-fast: false" in TEXT
    assert "workflow_dispatch" in TEXT


def test_workflow_uses_python_3_14_and_fastr_extra():
    assert 'python-version: "3.14"' in TEXT
    assert "python-version: \"3.13\"" not in TEXT
    assert "uv sync --locked --extra fastr" in TEXT


def test_workflow_uses_verified_latest_stable_action_releases():
    releases = {
        "actions/checkout": "v7.0.1",
        "actions/setup-python": "v7.1.0",
        "astral-sh/setup-uv": "v10.3.2",
        "actions/upload-artifact": "v7.0.2",
        "actions/download-artifact": "v8.0.2",
        "actions/setup-node": "v7.1.0",
        "actions/configure-pages": "v6.0.0",
        "actions/upload-pages-artifact": "v5.0.0",
        "actions/deploy-pages": "v5.0.1",
    }
    for action, version in releases.items():
        assert f"uses: {action}@{version}\n" in TEXT


def test_workflow_builds_gallery_after_matrix_success():
    site = TEXT.split("\n  site:\n")[1].split("\n  deploy:\n")[0]
    assert "needs: [group-a, group-b, group-c, mutations, t5, bbh]" in site
    job_if = next(line.strip() for line in site.splitlines() if line.strip().startswith("if:"))
    assert "!cancelled()" in job_if
    assert "needs.t5" not in job_if
    assert "needs.mutations.result == 'success'" in job_if
    assert all(f"needs.group-{x}.outputs.planned == 'true'" in job_if for x in "abc")
    assert "--output-dir site/public/plots" in site
    assert "run-id:" not in site
    assert "github-token:" not in site
    assert 'node-version: "24"' in site
    assert "npm test" in site
    assert "npm run build" in site
    assert "SITE_URL: ${{ steps.pages.outputs.origin }}" in site
    assert "BASE_PATH: ${{ steps.pages.outputs.base_path }}" in site
    assert "path: site/dist" in site
    assert "pages: read" in site
    assert "pages: write" not in site


def test_workflow_serializes_deployment_without_freshness_check():
    deploy = TEXT.split("\n  deploy:\n")[1]
    assert "needs: site" in deploy
    job_if = next(line.strip() for line in deploy.splitlines() if line.strip().startswith("if:"))
    assert job_if == "if: ${{ !cancelled() && needs.site.result == 'success' }}"
    assert "pages: write" in deploy
    assert "id-token: write" in deploy
    assert "name: github-pages" in deploy
    assert "url: ${{ steps.deployment.outputs.page_url }}" in deploy
    assert "group: github-pages" in deploy
    assert "cancel-in-progress: false" in deploy
    assert "freshness" not in deploy
    assert "gh api" not in deploy
    assert "uses: actions/deploy-pages@v5.0.1\n        id: deployment" in deploy
    assert "always()" not in deploy


def test_empty_matrix_skips_experiments_but_allows_gallery():
    experiment = TEXT.split("\n  experiment:\n")[1].split("\n  site:\n")[0]
    site = TEXT.split("\n  site:\n")[1].split("\n  deploy:\n")[0]
    assert "if: needs.matrix.outputs.matrix != '{\"include\":[]}'" in experiment
    assert "!cancelled()" in site
    assert "outputs.planned" in site
    assert "needs.experiment.result == 'success'" not in site
    assert "if: needs.experiment.result" not in site
    assert "pattern: cells-*" in site
    assert "experiment_runner aggregate" in site


def test_coverage_experiment_installs_clang():
    experiment = TEXT.split("\n  experiment:\n")[1].split("\n  site:\n")[0]
    guard = "if: matrix.needs_analyzers"
    install = (
        "sudo apt-get install -y clang llvm autoconf autotools-dev bison flex "
        "libfl-dev gperf make gcc g++ cmake python3 help2man libelf-dev jq"
    )
    assert guard in experiment
    assert "clang" in experiment
    assert "llvm" in experiment
    run_at = experiment.index("bash tools/run-measurement.sh")
    step = experiment[experiment.index(guard) : run_at]
    assert install in step
    assert "\n      - " not in step.split(install, 1)[0]
    assert "vvp" not in step
    assert "--enable-dev-gcov" not in TEXT


def test_all_configured_ids_assigned_exactly_once():
    import json
    import re
    lists = re.findall(r"experiment_ids: \|\s*(\[.*?\])", CALLER, re.S)
    assert len(lists) == 3
    ids = [item for group in lists for item in json.loads(group)]
    configured = json.loads((ROOT / "experiments.json").read_text())["experiments"]
    assert [e["id"] for e in configured if e["type"] == "mutations"] == ["34_mutations"]
    assert [e["id"] for e in configured if e["type"] == "bbh_failure_discovery"] == ["36_bbh_failure_discovery"]
    assert sorted(ids) == sorted(
        e["id"] for e in configured if e["type"] not in {"mutations", "t5_classification", "bbh_failure_discovery"}
    )


def test_experiment_commands_use_lockfile():
    paths = [ROOT / "README.md", ROOT / "tools/fast-filter/README.md",
             *ROOT.glob(".github/workflows/*.yml")]
    for path in paths:
        assert not re.search(r"\buv (run|sync)\b(?! --locked\b)", path.read_text()), path


def test_bbh_runs_once_and_publishes_only_rendered_reports():
    workflow = (ROOT / ".github/workflows/run-bbh.yml").read_text()
    assert "runs-on: ubuntu-24.04" in workflow
    assert "architecture: arm64" not in workflow
    assert CALLER.count("uses: ./.github/workflows/run-bbh.yml") == 1
    assert "workflow_call:" in workflow and "workflow_dispatch:" in workflow
    assert "tools/bbh.py collect" not in workflow
    assert "OPENROUTER" not in workflow
    assert workflow.index("tools/bbh.py download") < workflow.index(
        "uv run --locked --extra bbh python -m experiment_runner run 36_bbh_failure_discovery"
    )
    assert "name: bbh-results" in workflow
    assert "output/36_bbh_failure_discovery/results/" in workflow
    public = workflow.split("name: bbh-report", 1)[1]
    assert "k-10/" not in workflow
    for item in ("k-all/", "accuracy.csv", "wilcoxon.csv"):
        assert f"output/36_bbh_failure_discovery/{item}" in public
    assert "embeddings/" not in public and "results/" not in public
    site = CALLER.split("\n  site:\n")[1].split("\n  deploy:\n")[0]
    assert "needs.bbh.result == 'success'" in site
    assert "name: bbh-report" in site and "path: site/public/plots/36_bbh_failure_discovery" in site
    assert site.index("name: bbh-report") < site.index("npm run build")


def test_batch_steps_and_history():
    from spreadem.history import STEP_PREFIX
    from spreadem.schedule import MAX_STEPS

    workflow = (ROOT / ".github/workflows/run-experiments.yml").read_text()
    assert "--github-history" in workflow
    assert "actions: read" in workflow and "actions: read" in CALLER
    assert "actions: write" not in workflow
    assert "GITHUB_TOKEN:" not in workflow.split("\n  experiment:\n")[1]
    steps = workflow.split(f"      - name: {STEP_PREFIX}")[1:]
    assert len(steps) == MAX_STEPS
    for index, text in enumerate(steps):
        step = text.split("\n      - ", 1)[0]
        field = f"matrix.slots[{index}]"
        assert step.startswith("${{ " + field + " }}\n")
        assert f"steps.ready.outcome == 'success' && {field}" in step
        assert "!cancelled()" in step and f"!contains(fromJSON(steps.ready.outputs.completed), {index})" in step
        assert "MEASUREMENT_ID: ${{ " + field + " }}" in step
        assert "run: bash tools/run-measurement.sh" in step
        assert "continue-on-error" not in step
    for group in "abc":
        assert f"needs.group-{group}.outputs.batch_ids" in CALLER
