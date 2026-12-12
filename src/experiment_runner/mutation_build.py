"""Build two coverage analyzers and sample Mull IDs from the disabled binary's profiles."""

import hashlib
import json
import os
import random
import sqlite3
import subprocess
import sys
import tarfile
from bisect import bisect_right
from collections import Counter
from contextlib import closing
from operator import itemgetter
from pathlib import Path
from tempfile import TemporaryDirectory

from .mutation_log import MutationLog
from .mutation_observations import observe

TOOLS = Path(__file__).resolve().parents[2] / "tools/mutations"
CONFIG = TOOLS / "mull.yml"
REVISION = "f037ac50b419f675ea23fa38abfc363505d7b43a"  # Verilator v5.038
FLAGS = ["-O0", "-g", "-grecord-command-line", "-fprofile-instr-generate", "-fcoverage-mapping"]
PLUGIN = "-fpass-plugin=/usr/lib/mull-ir-frontend-18"


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _run(command, log, *, capture=False, cwd=None):
    command = list(map(str, command))
    env = {k: v for k, v in os.environ.items() if not k.startswith("cxx_")}
    env.update(MULL_CONFIG=str(CONFIG), LLVM_PROFILE_FILE="warmup.profraw")
    with log.stage("command", argv=command):
        return subprocess.run(command, cwd=cwd, env=env, check=True,
                              stdout=subprocess.PIPE if capture else sys.stderr).stdout


def _adapt_wrapper(wrapper):
    # dash drops keys containing ':' when the Perl wrapper invokes ulimit via sh.
    # Pass Mull keys to env *after* the shell, preserving stack and signal handling.
    code = wrapper.read_text()
    original = 'run(ulimit_stack_unlimited() . verilator_bin()'
    replacement = '''my @keys = grep { /^cxx_/ } keys %ENV;
    my $env = join("", map { "/usr/bin/env " . sh_escape($_ . "=" . $ENV{$_}) . " " } @keys);
    run(ulimit_stack_unlimited() . $env . verilator_bin()'''
    if code.count(original) != 1:
        raise RuntimeError("unexpected Verilator wrapper")
    wrapper.write_text(code.replace(original, replacement))


def _build(install, log):
    flags = FLAGS.copy()
    versions = {tool: _run([tool, "--version"], log, capture=True).decode().strip()
                for tool in ("clang++-18", "llvm-cov", "llvm-profdata")}
    if any("18.1.3" not in version for version in versions.values()):
        raise RuntimeError(f"expected Clang and LLVM 18.1.3, got {versions}")
    if install.name == "mutated":
        flags.append(PLUGIN)
        versions["mull"] = _run(["mull-runner", "--version"], log, capture=True).decode().strip()
        if "mull-ir-frontend-18 (mull 0.39.1, LLVM 18.1.3)" not in versions["mull"]:
            raise RuntimeError("expected Mull 0.39.1")
    metadata = dict(versions=versions, revision=REVISION, flags=flags)
    log.event("toolchain", **metadata)
    _run(["bash", TOOLS / "build.sh", install.resolve(), REVISION, " ".join(flags)], log)
    _adapt_wrapper(install / "bin/verilator")
    log.event("binary", sha256=_digest(install / "bin/verilator_bin"))
    return metadata


def build_baseline(work: Path, log: MutationLog) -> None:
    _build(work / "baseline", log)


def _archive(install):
    path = install.parent / "build.tar"
    with tarfile.open(path, "w") as archive:
        for entry in sorted(install.iterdir()):
            archive.add(entry, arcname=entry.name)
    return path


def check_disabled(name, expected, actual):
    if (Counter(expected["ids"]) != Counter(actual["ids"])
            or any(expected[k] != actual[k] for k in ("unknown", "timeout", "crash"))):
        raise RuntimeError(f"disabled Mull diagnostics differ for {name}")


def annotate(rows, data):
    # LLVM segments partition a source file into half-open ranges. Use the
    # active count at the operator, including zero-count branches on hot lines.
    segments = {Path(file["filename"]).resolve(): file["segments"]
                for unit in data["data"] for file in unit["files"]}
    for row in rows:
        ranges = segments.get(Path(row["file"]).resolve(), [])
        index = bisect_right(ranges, (row["line"], row["column"]), key=itemgetter(0, 1))
        if index:
            _, _, count, mapped, _, gap = ranges[index - 1]
            if mapped and not gap:
                row["hits"] = count


def normalize(row):
    # Mull uses the full checkout path as part of the activation key. Keep it
    # verbatim for execution, but compare and order IDs by repository path.
    path = Path(row["file"])
    relative = path.relative_to(path.parent.parent).as_posix()
    identity = row["id"].replace(f":{row['file']}:", f":{relative}:", 1)
    return dict(row, file=relative, normalized_id=identity)


def _discover(binary, scratch, log, *, include_uncovered=False):
    binary = binary.resolve()
    scratch = scratch.resolve()
    profile = scratch / "merged.profdata"
    inputs = sorted(scratch.rglob("*.profraw"))
    _run(["llvm-profdata", "merge", "-failure-mode=any", "-sparse", *inputs, "-o", profile], log)
    options = ["--include-not-covered"] if include_uncovered else []
    _run(["mull-runner", *options, "--dry-run", "--allow-surviving", "--reporters", "SQLite",
          "--report-name", "pool", "--coverage-info", profile, "--timeout", "120000",
          binary, "--", "--version"], log, cwd=scratch)
    with closing(sqlite3.connect((scratch / "pool.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute(
            "SELECT mutant_id AS id, mutator AS operator, filename AS file,"
            " line_number AS line, column_number AS 'column' FROM mutant"
        )]
    data = _run(["llvm-cov", "export", binary, "-instr-profile", profile,
                 "-skip-functions", "-skip-branches", "-skip-expansions"], log, capture=True)
    annotate(rows, json.loads(data))
    return [normalize(row) for row in rows]


def sample(candidates: list[dict], seed: int) -> list[dict]:
    pool = {row["id"]: row for row in candidates if (row.get("hits") or 0) > 0}
    if len(pool) < 100:
        raise ValueError(f"only {len(pool)} distinct covered mutants, need 100")
    ordered = sorted(pool.values(), key=lambda row: row.get("normalized_id", row["id"]))
    return random.Random(seed).sample(ordered, 100)


def prepare(base: dict, work: Path, log: MutationLog) -> dict:
    install = work / "mutated"
    metadata = _build(install, log)
    binary = install / "bin/verilator_bin"
    with TemporaryDirectory(dir=work) as directory:
        scratch = Path(directory)
        for index, name in enumerate(base["files"], 1):
            with log.stage("disabled", file=name, index=index, total=len(base["files"])):
                current = observe(work / "designs" / name, binary.with_name("verilator"),
                                  scratch / str(index), None, log)
                check_disabled(name, base["observations"][name], current)
        rows = _discover(binary, scratch, log)
    operators = json.loads(CONFIG.read_text())["mutators"]
    if any(row["operator"] not in operators for row in rows):
        raise RuntimeError("unexpected mutation operator")
    covered = {row["id"]: row for row in rows if row.get("hits")}
    missing = sum("hits" not in row for row in rows)
    zero = sum(row.get("hits") == 0 for row in rows)
    log.event("pool", total=len(rows), eligible=len(covered), missing=missing, zero=zero,
              duplicates=len(rows) - missing - zero - len(covered),
              operators=Counter(row["operator"] for row in covered.values()))
    selected = sample(rows, base["seed"])
    for index, row in enumerate(selected):
        log.event("selected", index=index, **row)
    result = dict(binary_sha256=_digest(binary), build_sha256=_digest(_archive(install)))
    log.event("archive", **result)
    return dict(**result, toolchain=metadata, operators=operators, mutants=selected)
