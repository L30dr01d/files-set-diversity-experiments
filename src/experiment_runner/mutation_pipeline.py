"""Portable stages for a single covered Verilator mutation campaign."""

import json
import shutil
import tarfile
from collections import Counter
from importlib.metadata import distribution
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic_ns

from .config import Experiment
from .mutation_build import REVISION, _digest as file_digest, build_baseline, prepare
from .mutation_filters import FILTER_JOBS, FILTERS, SEEDS, _digest, _hashes, baseline, filter_run, gather
from .mutation_log import MutationLog
from .mutation_observations import observe, reasons
from .paths import dataset_dir

LABELS = ("Original", "DPI", "RNI", "Pure random", "FAST 50%", "FAST line adequate")
SAMPLE_SIZE = 100
CATALOG = Path(__file__).with_name("issue_rules.json")
CATALOG_SHA256 = "93594782e4654d47698d5ef22e7458e14aca9cab774178876f2ec940b59f1b90"
CWM_REVISION = "febe1701aefc22c93eddd419a3cc1746b35a6cdc"


def _context(dataset, log):
    if file_digest(CATALOG) != CATALOG_SHA256:
        raise ValueError("unexpected issue catalog digest")
    source = distribution("cwm").read_text("direct_url.json")
    if json.loads(source or "{}").get("vcs_info", {}).get("commit_id") != CWM_REVISION:
        raise ValueError("unexpected CWM revision")
    return dict(experiment=log.experiment, dataset=dataset, seed=log.seed, cwm=CWM_REVISION,
                verilator=REVISION,
                catalog_sha256=CATALOG_SHA256, revision=json.loads(CATALOG.read_text())["revision"])


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        json.dump(data, stream, allow_nan=False)
    Path(stream.name).replace(path)


def _read(path):
    data = json.loads(path.read_text())
    if data.pop("sha256", None) != _digest(data):
        raise ValueError(f"mismatched digest for {path.name}")
    return data


def differences(base, current):
    if not isinstance(current, dict) or current.keys() != base.keys():
        raise ValueError("incomplete mutation observations")
    changed = {}
    for name, row in current.items():
        flags = ("crash", "timeout", "unknown")
        if (not isinstance(row, dict) or not isinstance(row.get("ids"), list)
                or type(row.get("returncode")) is not int
                or not isinstance(row.get("output_limit", False), bool)
                or not all(isinstance(item, str) and item for item in row["ids"])
                or not all(isinstance(row.get(key), bool) for key in flags)):
            raise ValueError(f"invalid observation for {name}")
        if diff := reasons(base[name], row):
            changed[name] = diff
    return changed


def _validate_sample(manifest):
    rows = manifest["mutants"]
    if (len(rows) != SAMPLE_SIZE or any(row["hits"] <= 0 for row in rows)
            or any(len({row[key] for row in rows}) != SAMPLE_SIZE
                   for key in ("id", "normalized_id"))):
        raise ValueError("expected 100 distinct covered mutations")


def _inputs(work, log):
    sets = _read(work / "sets.json")
    manifest = _read(work / "manifest.json")
    if (manifest["sets_sha256"] != _digest(sets) or manifest["seed"] != log.seed
            or sets["context"] != _context(sets["context"]["dataset"], log)):
        raise ValueError("mismatched mutation campaign")
    _validate_sample(manifest)
    return sets, manifest


def execute(index: int, work: Path, log: MutationLog) -> dict:
    if not 0 <= index < SAMPLE_SIZE:
        raise ValueError("invalid mutant index")
    sets, manifest = _inputs(work, log)
    selected = manifest["mutants"][index]
    mutant = selected["id"]
    designs = work / "designs"
    names = sets["members"]["original"]
    if _hashes([designs / name for name in names]) != sets["hashes"]:
        raise ValueError("designs differ from baseline")
    archive = work / "build.tar"
    if file_digest(archive) != manifest["build_sha256"]:
        raise ValueError("mismatched build digest")
    observations, durations = {}, {}
    counts = Counter()
    with TemporaryDirectory(dir=work) as directory:
        with tarfile.open(archive) as tar:
            tar.extractall(directory, filter="data")
        executable = Path(directory) / "bin/verilator"
        if file_digest(executable.with_name("verilator_bin")) != manifest["binary_sha256"]:
            raise ValueError("mismatched binary digest")
        for position, name in enumerate(names, 1):
            log.event("activating", mutant=mutant, file=name,
                      location=f"{selected['file']}:{selected['line']}:{selected['column']}")
            start = monotonic_ns()
            with TemporaryDirectory(dir=work) as scratch:
                row = observe(designs / name, executable, Path(scratch), mutant, log)
            observations[name] = row
            diff = reasons(sets["observations"][name], row)
            counts.update(diff)
            durations[name] = (monotonic_ns() - start) // 1_000_000
            log.event("comparison", file=name, mutant=mutant, reasons=diff, index=position,
                      total=len(names), elapsed_ms=durations[name])
    slowest = sorted(durations, key=durations.get, reverse=True)[:5]
    log.event("execution", mutant=mutant, reasons=counts, total=len(names),
              slowest=[dict(file=name, elapsed_ms=durations[name]) for name in slowest])
    return dict(index=index, mutant=mutant, manifest_sha256=_digest(manifest),
                observations=observations)


OUTCOMES = ("Unchanged", "Detected", "Crash", "Timeout", "Output limit")


def detection_row(files, observations, changed):
    # Flags describe the detection only when the comparison actually changed.
    def outcome(name):
        if name not in changed:
            return "Unchanged"
        obs = observations[name]
        if obs["timeout"]:
            return "Timeout"
        if obs.get("output_limit"):
            return "Output limit"
        return "Crash" if obs["crash"] else "Detected"

    return [outcome(name) for name in files]


def _count_detections(detected, members, changed):
    for i, subset in enumerate(members):
        detected[i] += bool(subset & changed.keys())


def aggregate(work: Path, log: MutationLog) -> dict:
    sets, manifest = _inputs(work, log)
    directory = work / "observations"
    paths = [directory / f"{index}.json" for index in range(SAMPLE_SIZE)]
    if set(paths) != set(directory.rglob("*.json")):
        raise ValueError("expected exactly 100 mutation jobs")
    digest = _digest(manifest)
    groups = sets["members"]
    if any(len(groups[name]) != len(SEEDS) for name in FILTERS):
        raise ValueError("incomplete mutation selections")
    members = [set(groups["original"])]
    members.extend(set(files) for name in FILTERS for files in groups[name])
    detected = [0] * len(members)
    counts = Counter()
    outcomes = []
    all_design_timeouts = 0
    for index, path in enumerate(paths):
        row = _read(path)
        if (row["index"] != index or row["mutant"] != manifest["mutants"][index]["id"]
                or row["manifest_sha256"] != digest):
            raise ValueError(f"wrong identity for mutation job {index}")
        changed = differences(sets["observations"], row["observations"])
        if all(obs["timeout"] for obs in row["observations"].values()):
            all_design_timeouts += 1
        for diff in changed.values():
            counts.update(diff)
        outcomes.append(detection_row(groups["original"], row["observations"], changed))
        _count_detections(detected, members, changed)

    def by_filter(values):
        return [values[:1]] + [values[i:i + len(SEEDS)] for i in range(1, len(values), len(SEEDS))]

    files = by_filter(list(map(len, members)))
    detected = by_filter(detected)
    log.event("totals", labels=LABELS, files=files, detected=detected, reasons=counts,
              total=len(members[0]) * SAMPLE_SIZE, all_design_timeouts=all_design_timeouts,
              mutants=SAMPLE_SIZE)
    return dict(labels=list(LABELS), files=files, detected=detected,
                designs=groups["original"], outcomes=outcomes,
                sampled=[row["normalized_id"] for row in manifest["mutants"]])


def _run(name, job, work, paths, context, log):
    if name == "baseline":
        build_baseline(work, log)
        return dict(baseline(paths, work, log), context=context)

    source = "sets.json" if name in ("execute", "aggregate") else "baseline.json"
    base = _read(work / source)
    if base["context"] != context or _hashes(paths) != base["hashes"]:
        raise ValueError("baseline context or dataset mismatch")
    if name in ("filter", "prepare", "execute"):
        designs = work / "designs"
        designs.mkdir(exist_ok=True)
        for path in paths:
            shutil.copyfile(path, designs / path.name)
    if name == "filter":
        return filter_run(*FILTER_JOBS[job], base, work, log)
    if name == "gather":
        rows = []
        for path in (work / "filters").rglob("*.json"):
            row = json.loads(path.read_text())
            if not isinstance(row, dict) or FILTER_JOBS.get(path.stem) != (row.get("name"), row.get("seed")):
                raise ValueError(f"invalid filter artifact {path.name}")
            rows.append(row)
        members = gather(base, rows, work, log)
        log.event("subsets", sizes={k: list(map(len, members[k])) for k in FILTERS})
        return dict(members=members, observations=base["observations"], hashes=base["hashes"],
                    context=context, baseline_sha256=_digest(base))
    if name == "prepare":
        sets = _read(work / "sets.json")
        if sets["baseline_sha256"] != _digest(base):
            raise ValueError("sets from a different baseline")
        manifest = dict(prepare(base, work, log), sets_sha256=_digest(sets), seed=log.seed)
        _validate_sample(manifest)
        return manifest
    if name == "execute":
        return execute(int(job), work, log)
    return aggregate(work, log)


def stage(name: str, exp: Experiment, work: Path, job: str = "", *, root=Path(".")) -> None:
    targets = dict(baseline="baseline.json", filter=f"filters/{job}.json", gather="sets.json",
                   prepare="manifest.json", execute=f"observations/{job}.json", aggregate="payload.json")
    if (name not in targets or (name == "filter" and job not in FILTER_JOBS)
            or (name == "execute" and job not in map(str, range(SAMPLE_SIZE)))
            or (name not in ("filter", "execute") and job)):
        raise ValueError("invalid mutation stage or job")
    key = f"{name}-{job}" if job else name
    log = MutationLog(work / "logs" / f"{key}.jsonl", exp.id, key, exp.options.get("seed", 0))
    target = work / targets[name]
    # A failed retry must not leave the previous result available to consumers.
    target.unlink(missing_ok=True)
    (work / "payload.json").unlink(missing_ok=True)
    if name in ("baseline", "filter"):
        (work / "sets.json").unlink(missing_ok=True)
    if name in ("baseline", "filter", "gather"):
        (work / "manifest.json").unlink(missing_ok=True)
    if name == "prepare":
        for index in range(SAMPLE_SIZE):
            (work / f"observations/{index}.json").unlink(missing_ok=True)
    with log.stage(name):
        dataset, = exp.datasets
        context = _context(dataset, log)
        paths = sorted(dataset_dir(root, dataset).glob("*.sv"))
        log.event("inputs", **context, count=len(paths))
        result = _run(name, job, work, paths, context, log)
        if name not in ("filter", "aggregate"):
            result["sha256"] = _digest(result)
        _write(target, result)
