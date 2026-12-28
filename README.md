# ci-experiments

Config-driven diversity experiments. Edit `experiments.json`, push, and browse the interactive plots on GitHub Pages. Use the PNG and SVG buttons there to export the current figure.

```bash
uv sync --locked --python 3.14 --extra fastr
uv run --locked --extra fastr pytest
uv run --locked --extra fastr python -m experiment_runner matrix --ids '["00_algo_similar_vs_diverse"]'
uv run --locked --extra fastr python -m experiment_runner run 20_algo_panhard_filter_rni
```

To update a dependency, change its exact version or Git commit in every affected `pyproject.toml`, run `uv lock`, and review the `uv.lock` diff. Commit the manifests and lockfile together. The locked commands above fail if they disagree.

Coverage builds use [Icarus `eb2f75a2`](https://github.com/steveicarus/iverilog/commit/eb2f75a2a2dc3ef110a323b0e32b08f162b05eae) and [Verilator `0207a719`](https://github.com/verilator/verilator/commit/0207a71900ec931471239dc4b6805a5c8dcd39d2). Update their full commits in `src/experiment_runner/instrumented_analyzers.py`. Mutation builds share the Verilator pin. A change to either commit selects a new coverage install under `output/analyzer-prefix/`. Only complete builds for that pair are reused. Earlier coverage runs did not record the compiler commits.

Also install dependencies for Panhard:
  - `brew install bash xz bc` on macOS. Put Homebrew’s bin directory first on `PATH` so Panhard can use Bash’s `readarray` builtin.
  - `sudo apt-get install xz-utils bc` on Debian/Ubuntu


Experiment types:

- `score_per_measure` — scatter per measure.
- `measure_per_set` — bar chart per dataset.
- `score_for_fastr` — FAST++ / FAST-CS budget lines.
- `score_for_random_filter` — leftover-% boxes; `tools[0]` filters, every tool is plotted.
- `score_for_panhard` — ten traces per dataset using seeds 0–9. Both Panhard implementations choose uniformly among exact ties for minimum DPI or RNI. Unseeded calls use fresh randomness.
- `timing_panhard_vs_fast_adequate` compares three filtering times in seconds for each dataset, ordered **panhard-optimized-rni**, **fast**, **panhard-rni**. Both Panhard runs time the full removal trace including setup. The stacked FAST bar separates Verilator line coverage preparation from a single coverage-preserving selection. Analyzer compilation is excluded. Historical results leave optimized times blank.
- `issues_after_filter_panhard` — issue counts after each removal using the selected ranking, plotted against the percentage of initial files remaining.
- `issues_after_filter_fast` — one dataset, ten FAST++ draws at 75%, 50%, 25%, line adequacy and MC/DC adequacy. Each instrumented compiler runs once per file. Boxplots show the percentage of initial files retained, total known-issue matches and distinct IDs. The bundled matching rules come from `found_issues` and the compiler command patterns at [verilog-model revision 0f0f983](https://github.com/DepTyCheck/verilog-model/tree/0f0f983edc699b857956f5e836269e970bffc41b/found_issues).
- `coverage_with_filter_fast` — one dataset with ten fresh line and MC/DC measurements per budget (100%, 75%, 50%, 25%). The figure shows coverage by budget and files kept for line, MC/DC, and joint adequacy. Columns are Verilator, Icarus, and Both. The rows show line coverage, MC/DC coverage, and adequacy. The Both column contains joint-tool adequacy results.
- `coverage_with_filter_panhard` — one column per dataset with diversity and its residual, line coverage, and MC/DC coverage. Instrumented Icarus and Verilator each run once per source in a dataset. LLVM merges the saved profiles independently for each subset in the full trace, including steps past the marked Panhard stop. If an analyzer times out on a source, the runner warns once and discards any partial profiles. All subsets omit that source for that analyzer. Set `"tools": []` for coverage experiments to use the built-in tools.

The pure random baseline uses sorted filenames and a configurable starting seed (default 0). Score and issue experiments run ten consecutive seeds and plot the minimum and maximum at each remaining-file count. Coverage uses the starting seed. Each experiment measures the full set and every removal through two files.

- `score_for_pure_random` plots Panhard, Levassor, Levassor v4, Poisson and NCD1 diversity, plus the Panhard residual. Vertical bands span the first Panhard decrease, first Levassor decrease and maximum Panhard plus residual across runs.
- `coverage_with_filter_pure_random` plots line and MC/DC coverage for Verilator and Icarus at each remaining file count.
- `issues_after_filter_pure_random` plots total matches and distinct diagnostic IDs against the percentage of files remaining.

For the standalone tool, run `uv run --locked pure-random-filter --seed 0 datasets/001_random_sv_50`. Add `--dont-stop` to print the final two paths.

Run `uv run --locked python -m experiment_runner run 37_panhard_vs_panhard_optimized` to compare `panhard-measure` (blue) and `panhard-optimized` (purple). Hover over each bar to see the score and elapsed time. The comparison covers the nine SystemVerilog sets from experiment 01, the five Java sets from 00 and `006_random_otk_50`. To check exact score equality before display rounding, run `RUN_PANHARD_COMPARISON=1 uv run --locked pytest tests/test_measure_per_set.py -k comparison_scores`.

All three Panhard-filter families (score, coverage and issues) require `"options": {"ranking": "dpi"}` or `"options": {"ranking": "rni"}`.

Coverage experiments require matching MC/DC-capable Clang and LLVM tools plus `jq`. Each draw runs independently. The runner merges its raw profiles with `llvm-profdata merge` and reads the line and MC/DC percentages from one `llvm-cov export -summary-only` report per analyzer.

The measure plots use consistent colors for Panhard (blue), Levassor (orange), Levassor v4 (pink), Poisson (green), and NCD1 (red). Coverage plots use Icarus `C0` and Verilator `C1`. The shared-suite column in `coverage_with_filter_fast` uses purple.
Spawned workers are capped at 4 GiB so a runaway score cannot take down the GitHub runner.

The t5 classification experiment reports its results in a table. BBH presents a static table and figures. Other experiments produce interactive Plotly figures. **Fit to scale** is the default. Coverage and files-kept percentages use 0–100%. Normalized scores use 0–1, expanding when needed to include residuals and adjusted scores outside that interval. **Fit to data** adjusts each Y-axis to its observations. Each ordinary job artifact includes one self-contained HTML preview per measurement. Open the numbered HTML files offline to inspect results and gaps. The accompanying JSON records use the same record fields: `experiment`, `measurement`, `dataset`, `column`, and `payload`. The payload holds the measurements specific to that experiment type. The gallery aggregates ordinary experiments from JSON. It receives the rendered BBH report separately.

Wherever Panhard and residual appear together, two dashed lines show the residual and `Panhard + residual − initial residual`. The latter starts at the initial Panhard score. Experiments 20, 21 and 31 compute it separately for each run before taking the minimum, median and maximum. Missing initial residuals exclude that run from the adjusted series.

In experiments 20, 21, 31 and 33, the thick line shows the median across runs at each remaining file count. Shading spans the minimum and maximum. Hover for all three values and the number of contributing runs. Gaps indicate that no runs supplied a value.

Experiments 20, 21 and 31 also mark the first decrease in each of Panhard and Levassor and the peak of Panhard plus residual. Each vertical band spans the observed event positions, with a line at their median. Runs without the event are excluded. Experiment 33 shows issues by percentage of files remaining and sums both tools’ counts within each run before calculating the combined median.

## Distributing experiments

Assign each ordinary experiment ID to one group in `.github/workflows/experiments.yml`. Each group calls `run-experiments.yml` with its own JSON list. SpreadEm checks each expanded matrix against the 256-job limit. To add a group, add another call and include its job and planning output in the gallery dependencies and condition. Disabled experiments stay in the lists and generate zero CI jobs.

SpreadEm schedules each experiment independently. Each batch shares setup and runs up to 12 named measurements sequentially, targeting 60 minutes of work. Setup and artifact upload add time. A longer measurement runs alone. The target never terminates a measurement.

Each CI planner reads GitHub Actions step history for the previous 20 completed runs of this workflow on the same branch. The estimate is the median of up to five recent successful first-attempt observations per measurement ID. Multiple observations in one run count as one median. Failed, skipped and restored steps are excluded. No timing artifacts are stored. Unknown measurements, including those with only old numbered steps, receive 30 minutes. Local planning uses this default unless you supply `--github-history` and a GitHub Actions environment with read access. Use `--ids` to preview one workflow group at a time.

Experiment IDs still select reports and CLI runs. Timing IDs describe the type, input datasets, tools, options and seed or draw. Changing the order of datasets preserves their history. The same work in two experiments shares estimates and runs separately. Numeric worker IDs remain valid for existing checkpoints. To run a single planned slot, use `worker <experiment-id> --measurement-id '<slot>' --results-dir results` with an exact string from the matrix's `slots` array.

Ordinary CI batching is automatic. The existing `parallelize` flag still determines whether FAST coverage uses the separate draw and adequacy format. Mutations, T5 classification and BBH failure discovery retain dedicated workflows. A failed measurement leaves later steps runnable. Seeded retries restore matching batch checkpoints from this workflow run. The gallery uses only active ordinary batch IDs so a replanned run cannot mix in obsolete batches. When adding a workflow group, pass its batch IDs to the gallery alongside the other groups.

```bash
uv run --locked --extra fastr python -m experiment_runner matrix --ids '["00_algo_similar_vs_diverse"]'
uv run --locked --extra fastr python -m experiment_runner worker 00_algo_similar_vs_diverse --results-dir results
uv run --locked --extra fastr python -m experiment_runner aggregate --results-dir results --output-dir output
```

To resume a seeded score or issue experiment, reuse its results directory. Each completed seed is checkpointed. The local `run` command keeps these checkpoints under `output/results/`. Use a fresh directory for an independent measurement. Keep generated gallery HTML and its sibling `plotly.min.js` together.

## Verilator mutations

Experiment `34_mutations` measures how many changes to Verilator each subset still detects. The original set has 150 designs in `009_random_sv_150`. DPI and RNI keep the first peak of Panhard plus residual over the full trace. Pure random draws a size from 2 through 150. FAST++ keeps 75 files and FAST adequate preserves the union of covered lines.

Each of the five filters runs ten times with selection seeds 0 through 9. Both **Files retained** and **Mutants detected** show the median, quartiles and minimum-to-maximum whiskers. Repeated subsets count separately. Constant results and the gray Original reference appear as flat boxes. RNI and FAST line adequate share their colors with the timing comparison.

The campaign uses seed 0 to sample 100 distinct mutations with positive LLVM coverage. Each mutant runs once per original design. All 50 subsets share these observations, and each detects the mutant at most once. [mull.yml](tools/mutations/mull.yml) pins 18 C++ operators on Verilator’s own source. [build.sh](tools/mutations/build.sh) checks the Mull 0.39.1 packages for LLVM 18.1.3. Both builds use [Verilator commit `0207a719`](https://github.com/verilator/verilator/commit/0207a71900ec931471239dc4b6805a5c8dcd39d2). CWM (`febe1701`) uses the bundled rules from `verilog-model` (`0f0f983e`).

### Reproduce on Ubuntu 24.04 amd64

Use Python 3.14, uv and Chrome for SVG export. The first command installs system packages with sudo. Run the Linux smoke checks before starting the full experiment.

```bash
bash tools/mutations/build.sh install
sudo apt-get install -y bc xz-utils jq
export PATH=/usr/lib/llvm-18/bin:$PATH
MULL_SMOKE=1 uv run --locked --python 3.14 --extra fastr pytest -xvs \
  tests/test_mutation_build.py tests/test_mutation_ci.py -k smoke
uv run --locked --python 3.14 --extra fastr python -m experiment_runner run 34_mutations
```

The smoke checks verify covered and uncovered locations, activate a known mutation through the relocated wrapper and run all stages on four designs with 100 mutants. The full run then builds a baseline and a Mull binary, checks 150 baseline and 150 disabled runs and executes 15,000 mutant observations. Local execution is serial. Each run activates a mutation in the same binary. The full experiment allows 10 seconds per activated design. A mutant that hangs on all 150 designs spends 25 minutes waiting for timeouts. Its job still succeeds and records one detection per nonempty set. The smoke test allows five seconds per activated design, so four hangs take 20 seconds. Baseline and disabled runs retain the 120-second limit. CI uses SpreadEm to schedule 50 independent jobs (five filters × seeds 0–9), then one job per mutant. DPI and RNI each run ten times even though Panhard currently ignores the seed. Each execution job downloads the same build archive.

On Linux, each activated Verilator process inherits a 4 GiB virtual address space limit. Combined stdout and stderr are capped at 8 MiB per design. The runner stops the process group if it exceeds the output cap and records `output_limit` separately. The workflow logs memory and disk usage every 60 seconds and prints the mutation ID, source location and design before each run. LLVM coverage uses one export thread and excludes `/usr/` and `obj_dir`. The mutation experiment leaves MC/DC disabled. FAST adequate uses per-design LCOV line IDs for selection. The baseline stage saves one sparse profile per design and merges all profiles with `llvm-profdata merge`. The gather stage merges each subset’s profiles against the same baseline binary. Both read the covered-line count from `llvm-cov export -summary-only`. FAST adequate must match the full dataset’s count.

For each design, compare the ordered list of CWM issue IDs (including duplicates) and the Verilator wrapper exit code against the original build. A difference in either detects the mutant once in each set containing that design. Unmatched text and crash flags are logged separately and do not affect scoring. The same comparison must pass with mutations disabled. Baseline and disabled runs must produce usable LLVM coverage. A timeout or output overflow terminates the activated run and the runner records its exit code. Missing results, build errors and fewer than 100 eligible mutants block publication. The reusable `run-mutations.yml` workflow publishes only the validated `cells-34_mutations` result to the gallery. Set `disable_reason` to skip this campaign in CI.

After the baseline stage, run a single selection with `uv run --locked --extra fastr python -m experiment_runner mutation-stage 34_mutations filter --work work --job rni-3`. This writes one row to `work/filters/rni-3.json`. Gather requires all 50 rows. Use a fresh work directory when upgrading from the old five-artifact format.

### Inspect slow designs, filter peaks and detection reasons

The heatmap ranks mutants by the number of files detecting them and files by the number of mutants they detect. Each row label gives the zero-based mutant index and detecting file count. Hover over a cell for the mutation, filename and outcome. Select **All** to include undetected mutants. Crash, timeout and output limit colors describe detections under the same scoring rule as the box plots. In the result payload, `outcomes[i][j]` corresponds to `sampled[i]` and `designs[j]` before sorting. Older cells without these fields still render the box plots.

Local outputs include `output/34_mutations.{html,svg}`, subset membership in `output/34_mutations/sets.json` and sampled IDs and build metadata in `manifest.json`. Each filter’s entry in `sets.json` contains ten file lists in seed order. The `files` and `detected` arrays in `payload.json` follow label order, with one value for Original and ten values per filter in matching seed order. Regenerate older single-run mutation results before rendering. Logs append on retries. Use a fresh directory for independent runs. In CI, download the relevant `mutation-logs-<job>-<index>-<attempt>` artifacts, including those from failed jobs. The job logs show durations, pool size, retained files, detections and timeout counts. The aggregate job warns if every mutant timed out on every design.

```bash
cd output/34_mutations/logs
jq -s 'map(select(.event=="comparison")) | sort_by(-.elapsed_ms) | .[:10] | .[] | [.job,.file,.elapsed_ms]' execute-*.jsonl
jq 'select(.event=="peak") | [.job,.index,.count]' filter-*.jsonl
jq 'select(.event=="comparison" and (.reasons|length)>0) | [.mutant,.file,.reasons]' execute-*.jsonl
```

## t5 file classification

The preparation job caches only `t5.zip` in GitHub Actions under `t5-zip-<SHA-1>`. On a cache miss it downloads the archive from the configured mirror or the Internet Archive. Every run verifies the checksum and class counts and regenerates the ten manifests, including on cache hits. If a restored ZIP fails verification, delete its entry under **Actions → Caches** and rerun preparation.

Experiment `35_t5_classification` runs exhaustive 1-NN on the [original t5 ZIP capture](https://web.archive.org/web/20220120173612id_/http://roussev.net/t5/t5-corpus.zip). We verified the complete ZIP locally against the publisher’s SHA-1 and confirmed the file and class counts. Retrieval on GitHub-hosted runners and the four hosted seed-0 trials remain pending. A local ZIP or HTTPS mirror must match SHA-1 `183f68b1626feec47653fda7391cfbf21e0e0ded` and the expected 4,457 files and label counts. Keep corpus files outside the checkout and Pages.

For a local pilot on Ubuntu 24.04 with GCC, libstdc++ and uv, run from the repository root. Replace the source with your local path or the capture URL.

```bash
(
work=$(mktemp -d) || exit 1
echo "Pilot directory: $work"
runner=(uv run --locked --python 3.14 python -m experiment_runner)
"${runner[@]}" t5-matrix 35_t5_classification --pilot || exit 1
"${runner[@]}" t5-prepare 35_t5_classification --source /path/to/t5.zip --work "$work" || exit 1
status=0
for method in lzjd mlzjd1 mlzjd2 levassor; do
  "${runner[@]}" t5-trial 35_t5_classification --pilot --method "$method" \
    --seed 0 --work "$work" --results-dir "$work/results" || status=1
done
exit "$status"
)
```

The replication assumes Python 3.14 shuffles of sorted relative POSIX paths with seeds 0–9. Each method uses the same first 450 queries, next 4,000 ordered references and seven unused files for each seed. We retain duplicates, skip stratification and count every query. The earliest reference wins a tie. MLZJD retains the empty prefix when trimming removes the whole phrase. Each trial prepares fresh features and evaluates 1,800,000 distances using the same available CPU allowance and read-only features.

Every **Experiments** run and every direct **Run t5 classification** dispatch schedules four seed-0 pilots. The `35_t5_classification` entry in `experiments.json` controls the full experiment. With no `disable_reason`, CI schedules 40 additional trials across seeds 0–9 (44 jobs total). Set a nonempty `disable_reason` to run only the four pilots. Preview the combined matrix with `uv run --locked python -m experiment_runner t5-matrix 35_t5_classification --with-pilot`.

Pilots and full trials share one preparation job and the one-day `t5-inputs` artifact. Optionally set repository variable `T5_ARCHIVE_URL` to an HTTPS mirror. Both groups can start as soon as the inputs are ready. Each full seed-0 trial runs independently of its pilot. Check the job logs for machine and GCC versions, memory, disk, peak process RSS and separate preprocessing and classification times. Linux workers have a 4 GiB address space limit and each hosted trial job has six hours.

Inspect pilot JSON in `pilot-35_t5_classification-<method>-0`. Only full `cells-35_t5_classification-<method>-<seed>` artifacts enter the gallery through **Experiments**. A direct dispatch does not deploy Pages. Missing full trials are listed in place of the summary table, and duplicate or inconsistent results invalidate the t5 report while other entries can still publish.

## Experiment gallery

The static site in `site/` uses Astro and locally bundled Blades CSS.

```bash
mkdir -p site/public/plots
cp output/*.{html,js} site/public/plots/
npm --prefix site install
npm --prefix site test
npm --prefix site run dev
```

`npm --prefix site run build` writes `site/dist/`; `npm --prefix site run preview`
serves that production build. To test a repository subpath:

```bash
SITE_URL=https://example.github.io BASE_PATH=/ci-experiments/ npm --prefix site run build
```

## Dataset helper scripts

```bash
python tools/copy_file.py --input /path/to/file --output-dir datasets/027_one_sv_file_25 --count 25
python tools/copy_idr_flat.py --input ../deptycheck --output datasets/031_deptycheck_original
```

`copy_idr_flat` appends the file count to the output directory name. Dataset 031 contains the first 192 files in filename order from the original 384-file set. To regenerate datasets 032–035 and 047–071 from the checked-in subset, run

```bash
src=datasets/031_deptycheck_original_192
python tools/rename_lowercase_idents.py --input-dir "$src" --output-dir datasets/032_deptycheck_renamed_same_length_192 --mode same-length --seed 0
python tools/rename_lowercase_idents.py --input-dir "$src" --output-dir datasets/033_deptycheck_renamed_same_length_2_192 --mode same-length --seed 1
python tools/rename_lowercase_idents.py --input-dir "$src" --output-dir datasets/034_deptycheck_renamed128_192 --mode 128 --seed 0
python tools/rename_lowercase_idents.py --input-dir "$src" --output-dir datasets/035_deptycheck_renamed128_2_192 --mode 128 --seed 1
python tools/combine_datasets.py \
  datasets/031_deptycheck_original_192 \
  datasets/032_deptycheck_renamed_same_length_192 \
  datasets/033_deptycheck_renamed_same_length_2_192 \
  datasets/034_deptycheck_renamed128_192 \
  datasets/035_deptycheck_renamed128_2_192 \
  --start 47 --max-level 4
```

`rename_lowercase_idents` renames lowercase-starting tokens while preserving keywords and capitalized words. The combination command prefixes filenames with their source ID and writes 10 pairs (384 files each), 10 triples (576 each), and 5 four-way combinations (768 each).

Set an experiment's optional `disable_reason` to a nonempty string to exclude it from CI and display the reason in the gallery. Manual runs remain available.

## BBH output collection

`tools/bbh.py` uses the Python standard library. Run from the repository root.
The download command caches and verifies a [pinned BBH archive](https://github.com/suzgunmirac/BIG-Bench-Hard/tree/9ee07bd481feebf959a6b59d61ea57bdcf30964d/bbh)
and lists task names. Dry runs and labeling work without credentials.

```bash
python3 tools/bbh.py download
python3 tools/bbh.py collect --dry-run
```

Set `OPENROUTER_API_KEY` in the shell environment before collecting. Each
successful completion uses a separate paid request. Start with two inputs,
inspect the raw responses, then resume the pilot or the full collection.

```bash
python3 tools/bbh.py collect --tasks dyck_languages navigate --limit 6
python3 tools/bbh.py label
# Complete the two-task pilot (1,500 total completions)
python3 tools/bbh.py collect --tasks dyck_languages navigate
# Complete all 26 paper tasks (18,783 total, including the pilot)
python3 tools/bbh.py collect
python3 tools/bbh.py label
```

The default is three independent trials for each of 6,261 inputs. To change
this, pass the same `--repeats N` to collect and label. Lower counts reuse the
first N trials. Upstream also includes `web_of_lies`, available via `--tasks`.
Use `--workers 1` for serial requests (default 4). Run one collector per output
directory. A connection reset, timeout, incomplete response, malformed JSON
or transient HTTP error restarts the affected trial from a fresh request.
The collector retries up to three times after 2, 4 and 8 seconds, honoring
numeric `Retry-After` headers. It logs the trial path and retry delay.
If retries run out, rerun the command to fill missing slots. Saved trials
are reused. A provider may charge for a request even if its response was lost,
so `--limit` bounds new completions, not the number of HTTP attempts.

The experiment reads committed responses and labels under `output/bbh/`.
Use `--root PATH` before the subcommand for independent collections.

- `bbh.zip` stores the original inputs and targets. Indexes start at zero.
- `raw/<task>/<index>-<trial>.json` stores the request body, full OpenRouter
  response including usage, timestamp, BBH revision and identifiers. Trials
  start at one. Dyck responses use `raw/dyck_languages/v2/` for the revised
  prompt with an unbracketed placeholder. Collection and labeling ignore the
  original Dyck files in its parent directory. Changed requests cannot
  silently reuse old responses.
- `python3 tools/bbh.py label --tasks navigate` reports input failure rate and
  response accuracy offline and writes `labels-3-navigate.jsonl` at the default
  repeat count. Multiple task names produce separate files and summaries.
- `labels-N.jsonl` is rebuilt offline across the paper tasks and any collected
  web_of_lies data. Each row gives the expected answer, per-trial grades and
  raw paths. Incomplete inputs have null correctness ratio and failure label.

The collector uses `openai/gpt-4o-mini`, temperature 1, a 1,024-token output
limit and task-specific format instructions. These settings and three trials
are reproduction choices. Three upstream questions split names across options,
so those prompts request the full name. The grader takes the last occurrence of
`The answer is` or `The final answer is`, allowing introductory text, quotes
and backticks. For multiple-choice targets, it accepts a bare option letter
or a leading parenthesized letter with optional text, such as `(C) Forrest Gump`.
It rejects answers with multiple parenthesized option letters. Other answers
must match the full target, ignoring case and whitespace variation and
accepting compact Dyck brackets. Format errors,
refusals and truncations count as incorrect and have distinct statuses.
API errors leave the trial missing. An input fails below 50% correct.

## 36 · BBH failure discovery

On push or manual dispatch, the Experiments workflow runs experiment 36 in its own **bbh** job alongside the three groups, mutations and t5. The gallery waits for BBH to succeed and displays Table I, Figures 2–4 and individual task curves. The job uses the committed responses and labels. It caches the archive and model across runs and recomputes the rankings each time. No OpenRouter credentials are needed.

For an isolated run, dispatch **Run BBH failure discovery** in Actions. Download `bbh-results` for the raw task checkpoints and manifest or `bbh-report` for the PNG, PDF and CSV files. Standalone runs do not deploy Pages.

### Local testing

This experiment replays the BBH portion of [Yoon, Feldt and Yoo, RQ1](https://arxiv.org/abs/2501.13480). It uses the [generic ART selector](tools/art-filter/README.md). Run from the repository root. Use the following smoke tests locally. They verify the archive and labels and exercise selection on small fixtures. Run the full experiment in GitHub Actions.

```bash
uv sync --locked --extra bbh
uv run --locked --extra bbh python tools/bbh.py download
uv run --locked --extra bbh pytest -q tests/test_bbh_*.py
```

### Experiment settings

The default process limit is the smaller of eight and the available CPU count. Workers own independent tasks and reuse distance calculations across repetitions. Rerunning validates and resumes task checkpoints. The experiment uses all 6,261 inputs from the 26 BBH tasks in Table I, excluding `web_of_lies`. The seed controls ordering only. The previous 100-input subset manifest in `datasets/bbh/pool-2025.json` is retained for historical comparisons.

Under `output/36_bbh_failure_discovery/`, `k-all/` contains Table I, Figures 2–4, individual task plots, all variant APFDs and comparisons with published values. The top-level accuracy.csv reports counts and accuracy for each complete task. wilcoxon.csv gives paired two-sided tests across task means with Holm adjustment across nine comparisons. The results directory stores the complete permutations, prefix counts and settings. Re-render directly without model loading in the prepared environment.

```bash
uv run --locked --extra bbh python -c 'from pathlib import Path; from experiment_runner.bbh.report import render; d=Path("output/36_bbh_failure_discovery"); render(d/"results", d)'
```

Each input fails when fewer than two of its three archived GPT-4o-mini responses pass grading. Every method uses every input in each task in every repetition. ART evaluates all remaining candidates at each step. APFD is the trapezoidal area under cumulative failure discovery on a 0–100 scale. Zero-failure tasks have undefined APFD and are excluded from paired comparisons. Random and ART use 100 repetitions. TSDm uses the Panhard DPI elimination rule once per task, starting the priority order with the last pair sorted by input ID. Table I and Figures 2–3 use full references. Figure 2 rounds each percentage budget down to a whole number of inputs per task, then averages the task percentages with equal weight for each repetition. TSDm contributes one deterministic point per budget. Figure 3 shades one sample standard deviation. Figure 4 compares task means under full and passing-only references.

Interpret differences cautiously. The paper leaves several parameters unspecified, including the checkpoint and candidate size. Its Figure 3 reports 89/250 failures for Dyck and 6/250 for Navigate. Our archive has 246/250 and 22/250 respectively. This limits Dyck APFD to 49.2–50.8. The published numbers come from Table I and are included for comparison only.
