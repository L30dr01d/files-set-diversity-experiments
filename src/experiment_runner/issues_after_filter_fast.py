import json
from functools import cache, partial
from pathlib import Path

from cwm import Needle, parse_messages
from fast_filter.reduce import reduce_paths
from fast_filter.suite import list_test_files

from .coverage_with_filter_fast import (
    FILTER_DRAWS, _default_adequate, _stored_profiles, adequate_draws,
)
from .instrumented_analyzers import (
    ANALYZERS, DESIGN_TIMEOUT_SECONDS, default_run_file, ensure_analyzers,
)
from .paths import dataset_dir


@cache
def _rules(tool):
    catalog = json.loads(Path(__file__).with_name("issue_rules.json").read_text())
    rules = catalog[tool]
    rules["needles"] = [Needle(*record) for record in rules["needles"]]
    return rules


def matched_ids(tool, text):
    result = parse_messages(text, **_rules(tool))
    return [match.needle_id for match in result.matches]


SETS = ("Original", "75%", "50%", "25%", "Line adequate", "MC/DC adequate")
METRICS = (("files", "Files retained"), ("total", "Total matches"), ("unique", "Unique issues"))


_capture_file = partial(default_run_file, capture=True)


def file_matches(tool, paths, run_file, output_dir):
    profiles = _stored_profiles(tool, paths, run_file, output_dir, DESIGN_TIMEOUT_SECONDS)
    matches = {}
    for path, profile in zip(paths, profiles, strict=True):
        if profile is None:
            raise RuntimeError(f"missing {tool} profile for {path}")
        text = (output_dir / tool / path.name / "diagnostics.txt").read_text(errors="replace")
        matches[path] = diagnostic_ids(tool, path, text)
    return profiles, matches


def normalize_diagnostics(path, text):
    # Upstream matches top.sv; dataset names can contain commas.
    return text.replace(f"{path}:", "top.sv:")


def diagnostic_ids(tool, path, text):
    return matched_ids(tool, normalize_diagnostics(path, text))


def issue_counts(selected, matches):
    ids = [issue for path in selected for issue in matches[path]]
    return dict(files=len(selected), total=len(ids), unique=len(set(ids)))


def run_issues_after_filter_fast(
    experiment, root, *, output_dir, run_file=_capture_file,
    reduce_fn=reduce_paths, adequate_fn=_default_adequate,
):
    if len(experiment.datasets) != 1:
        raise ValueError("issues_after_filter_fast requires exactly one dataset")
    files_dir = dataset_dir(root, experiment.datasets[0])
    paths = [p for p in list_test_files(files_dir) if p.suffix.lower() == ".sv"]
    if not paths:
        raise ValueError(f"no SystemVerilog files in {files_dir}")
    if run_file is _capture_file:
        ensure_analyzers()
    by_name = {p.name: p for p in paths}
    budgets = []
    for _ in range(FILTER_DRAWS):
        selections = []
        for percent in (75, 50, 25):
            names = reduce_fn(paths, "FAST++", percent) if len(paths) * percent >= 100 else []
            selections.append([by_name[name] for name in names])
        budgets.append(selections)
    results = {}
    for tool, label, _ in ANALYZERS:
        profiles, matches = file_matches(tool, paths, run_file, output_dir)
        goals = [adequate_draws(paths, {tool: profiles}, goal, adequate_fn,
                                output_dir / "adequate" / tool / goal)
                 for goal in ("line", "mcdc")]
        results[tool] = []
        for i, (budget, line, mcdc) in enumerate(zip(budgets, *goals, strict=True), 1):
            draw = {}
            for category, selected in zip(SETS, (paths, *budget, line, mcdc), strict=True):
                if len(selected) != len(set(selected)):
                    raise ValueError(f"duplicate file in {category} selection")
                counts = draw[category] = issue_counts(selected, matches)
                print(f"{label} draw {i} {category}: {len(selected)} files, "
                      f"{counts['total']} total matches, {counts['unique']} unique issues")
            results[tool].append(draw)
    return results
