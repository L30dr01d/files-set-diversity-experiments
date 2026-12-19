"""Portable per-design baseline and five independent mutation filter jobs."""

import hashlib
import json
import random
import subprocess
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import panhard_filter
import pure_random_filter
from fast_filter import budget_from_percent
from fast_filter.reduce import reduce_paths
from fast_filter.suite import write_suite_file

from .coverage_with_filter_fast import _default_adequate
from .instrumented_analyzers import _export_command
from .mutation_log import MutationLog
from .mutation_observations import observe
from .plotting import peak_position

SEEDS = range(10)
FILTERS = ("dpi", "rni", "random", "fast", "adequate")


def _hashes(paths):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def _line_hits(image, scratch, catalog):
    command = _export_command([image], sorted(scratch.glob("*.profraw")), scratch)
    # LCOV's DA records include executable lines between LLVM segment boundaries.
    command.extend(["-format=lcov", "-skip-functions", "-skip-branches"])
    data = subprocess.check_output(command, text=True)
    hits = set()
    source = None
    for row in data.splitlines():
        if row.startswith("SF:"):
            source = row[3:]
        elif row.startswith("DA:"):
            line, count, *_ = row[3:].split(",")
            if source and int(count) > 0:
                hits.add(catalog.setdefault((source, int(line)), len(catalog)))
    if not hits:
        raise RuntimeError("baseline LLVM profile has no covered lines")
    return sorted(hits)


def _covered_lines(work, files):
    image = work / "baseline/bin/verilator_bin"
    profiles = [work / "profiles" / f"{name}.profdata" for name in files]
    with TemporaryDirectory(dir=work) as directory:
        command = _export_command([image], profiles, Path(directory))
        report = subprocess.check_output([*command, "-summary-only"])
    covered = json.loads(report)["data"][0]["totals"]["lines"]["covered"]
    if type(covered) is not int or covered <= 0:
        raise RuntimeError("invalid LLVM covered line count")
    return covered


def baseline(paths: list[Path], work: Path, log: MutationLog) -> dict:
    paths = sorted(paths, key=lambda p: p.name)
    files = [p.name for p in paths]
    if len(files) < 2 or len(set(files)) != len(files) or any(p.suffix != ".sv" for p in paths):
        raise ValueError("expected at least two distinct .sv files")
    executable = work / "baseline/bin/verilator"
    observations, lines, catalog = {}, {}, {}
    profiles = work / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    for index, path in enumerate(paths, 1):
        with log.stage("profile", file=path.name, index=index, total=len(paths)):
            with TemporaryDirectory(dir=work) as directory:
                scratch = Path(directory)
                observations[path.name] = observe(path, executable, scratch, None, log)
                lines[path.name] = _line_hits(executable.with_name("verilator_bin"), scratch, catalog)
                # Reuse the sparse profile produced for FAST's per-design line IDs.
                (scratch / "merged.profdata").replace(profiles / f"{path.name}.profdata")
    covered = _covered_lines(work, files)
    log.event("coverage", covered=covered)
    return dict(seed=log.seed, files=files, hashes=_hashes(paths), observations=observations,
                lines=lines, covered=covered)


def _trace(name, paths, log):
    previous = set(paths)

    def record(step, elapsed_ms=None):
        nonlocal previous
        current = set(step.remaining)
        removed = next(iter(previous - current), None)
        metrics = {}
        if elapsed_ms is not None:
            metrics = dict(score=step.score, residual=step.residual, sum=step.score + step.residual,
                           elapsed_ms=elapsed_ms)
        log.event("step", removed=removed.name if removed else None,
                  count=step.remaining_count, **metrics)
        previous = current

    if name == "random":
        result = pure_random_filter.filter_paths(paths, seed=log.seed)
        log.event("target", count=result.stop_count)
        for step in result.steps:
            record(step)
        return [p.name for p in result.kept]

    result = panhard_filter.filter_paths(paths, ranking=name, dont_stop=True, on_step=record)
    steps = result.steps
    peak = peak_position(range(len(steps)), [s.residual for s in steps], [s.score for s in steps])
    log.event("peak", index=peak, count=steps[peak].remaining_count)
    return [p.name for p in steps[peak].remaining]


def _fast(name, paths, base, work, log):
    import numpy as np

    # FAST-R uses both module-level RNGs, including sklearn's random projection.
    python_state, numpy_state = random.getstate(), np.random.get_state()
    try:
        random.seed(log.seed)
        np.random.seed(log.seed)
        if name == "fast":
            log.event("budget", percent=50, count=budget_from_percent(len(paths), 50))
            return reduce_paths(paths, "FAST++", 50)
        with TemporaryDirectory(dir=work) as directory:
            suite, whitebox = Path(directory) / "suite.txt", Path(directory) / "whitebox.txt"
            write_suite_file(paths, suite)
            with whitebox.open("w") as stream:
                for path in paths:
                    print(*(f"L{i}" for i in base["lines"][path.name]), file=stream)
            ids = _default_adequate(suite, whitebox)
            if any(not 1 <= i <= len(paths) for i in ids):
                raise ValueError("invalid FAST adequate ID")
            return [paths[i - 1].name for i in ids]
    finally:
        random.setstate(python_state)
        np.random.set_state(numpy_state)


def _validate(name, base, files):
    if (name not in FILTERS or not isinstance(files, list) or not files
            or sorted(set(files)) != files or not set(files) <= set(base["files"])):
        raise ValueError(f"invalid mutation subset {name}")
    if name == "fast" and len(files) != budget_from_percent(len(base["files"]), 50):
        raise ValueError("wrong FAST budget")
    if name in ("dpi", "rni", "random") and len(files) < 2:
        raise ValueError(f"too few files for {name}")


def select(name: str, base: dict, work: Path, log: MutationLog) -> list[str]:
    if name not in FILTERS or log.seed not in SEEDS:
        raise ValueError("unknown filter or mismatched seed")
    paths = [(work / "designs" / file).absolute() for file in base["files"]]
    if _hashes(paths) != base["hashes"]:
        raise ValueError("designs differ from baseline")
    if name in ("fast", "adequate"):
        files = _fast(name, paths, base, work, log)
    else:
        files = _trace(name, paths, log)
    files.sort()
    _validate(name, base, files)
    return files


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def filter_runs(name: str, base: dict, work: Path, log: MutationLog) -> list[dict]:
    if log.seed != base["seed"]:
        raise ValueError("mismatched campaign seed")
    rows = []
    for seed in SEEDS:
        run_log = replace(log, seed=seed)
        with run_log.stage("selection", filter=name):
            files = select(name, base, work, run_log)
            rows.append(filter_row(name, base, files, seed))
    return rows


def filter_row(name: str, base: dict, files: list[str], seed: int) -> dict:
    return _row(name, files, seed, _digest(base))


def _row(name, files, seed, digest):
    params = {
        "dpi": dict(ranking="dpi", dont_stop=True),
        "rni": dict(ranking="rni", dont_stop=True),
        "random": dict(dont_stop=False, target=len(files)),
        "fast": dict(algorithm="FAST++", percent=50),
        "adequate": dict(goal="line"),
    }
    return dict(name=name, files=files, seed=seed, baseline=digest,
                membership=_digest(files), params=params[name])


def gather(base: dict, rows: list[dict], work: Path, log: MutationLog) -> dict:
    expected = {(name, seed) for name in FILTERS for seed in SEEDS}
    if (len(rows) != len(expected)
            or any(not isinstance(row, dict) or type(row.get("seed")) is not int for row in rows)
            or {(row.get("name"), row["seed"]) for row in rows} != expected):
        raise ValueError("expected exactly one row per mutation filter and seed")
    digest = _digest(base)
    selected = {name: [] for name in FILTERS}
    coverage = {}
    for row in sorted(rows, key=lambda row: row["seed"]):
        name, files, seed = row["name"], row.get("files"), row["seed"]
        _validate(name, base, files)
        if row != _row(name, files, seed, digest):
            raise ValueError(f"mismatched filter inputs for {name}")
        key = tuple(files)
        if key not in coverage:
            coverage[key] = _covered_lines(work, files)
        covered = coverage[key]
        log.event("retained", filter=name, selection_seed=seed, files=files, count=len(files),
                  covered=covered, total_lines=base["covered"])
        if name == "adequate" and covered != base["covered"]:
            raise ValueError("FAST adequate lost line coverage")
        selected[name].append(files)
    return {"original": base["files"], **selected}
