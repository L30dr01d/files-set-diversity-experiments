"""One independent exhaustive t5 classification trial."""

import math
import mmap
import multiprocessing
import os
import platform
import resource
import shutil
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

from experiment_runner.timeout import WORKER_MEMORY_BYTES, _apply_memory_cap

from . import corpus, levassor

TRIMS = {"lzjd": 0, "mlzjd1": 1, "mlzjd2": 2}
METHODS = (*TRIMS, "levassor")
WINDOW_BYTES = 64 * 1024**2
_SOURCE = Path(__file__).resolve().parent
_RECORD = struct.Struct("<Q16384s")
_sketches: mmap.mmap


def available_workers() -> int:
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def _open_sketches(path: Path) -> None:
    global _sketches
    _apply_memory_cap(WORKER_MEMORY_BYTES)
    with path.open("rb") as stream:
        _sketches = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)


def _sketch(index: int) -> levassor.Sketch:
    count, registers = _RECORD.unpack_from(_sketches, index * _RECORD.size)
    return levassor.Sketch(registers, count)


def _nearest(query: int, query_count: int, total: int) -> tuple[int, int, float, int]:
    source = _sketch(query)
    best = math.inf
    comparisons = 0
    winner = -1
    for i in range(query_count, total):
        score = levassor.distance(source, _sketch(i))
        comparisons += 1
        if not math.isfinite(score):
            raise ValueError("nonfinite Levassor distance")
        if score < best:
            best, winner = score, i - query_count
    return query, winner, best, comparisons


def _levassor(paths: list[Path], count: int, workers: int, scratch: Path):
    packed = scratch / "sketches"
    if shutil.disk_usage(scratch).free < _RECORD.size * len(paths):
        raise OSError("insufficient free disk for t5 sketches")
    start = perf_counter()
    with packed.open("wb") as stream:
        for path in paths:
            sketch = levassor.prepare_file(path)
            if len(sketch.registers) != 1 << 14:
                raise ValueError("unexpected Levassor register count")
            stream.write(_RECORD.pack(sketch.unique_count, sketch.registers))
    preprocessing = perf_counter() - start
    print(f"t5 preprocessing_s={preprocessing}", file=sys.stderr, flush=True)

    start = perf_counter()
    results = [None] * count
    comparisons = 0
    with ProcessPoolExecutor(
        workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_open_sketches,
        initargs=(packed,),
    ) as pool:
        futures = [pool.submit(_nearest, q, count, len(paths)) for q in range(count)]
        for future in as_completed(futures):
            q, ref, score, evaluated = future.result()
            results[q] = (q, ref, score)
            comparisons += evaluated
    return preprocessing, perf_counter() - start, comparisons, results


def _native(paths: list[Path], count: int, trim: int, workers: int, scratch: Path) -> str:
    subprocess.run(
        [
            "g++",
            "-std=c++20",
            "-O3",
            "-pthread",
            _SOURCE / "main.cpp",
            _SOURCE / "lz.cpp",
            "-o",
            "trial",
        ],
        cwd=scratch,
        check=True,
    )
    args = [trim, count, workers, WINDOW_BYTES, WORKER_MEMORY_BYTES]
    return subprocess.check_output(
        ["./trial", *map(str, args)],
        cwd=scratch,
        input=b"".join(os.fsencode(path.resolve()) + b"\0" for path in paths),
    ).decode("ascii")


def _parse(output: str):
    header, *rows = output.splitlines()
    preprocessing, classification, comparisons = header.split()
    winners = [(int(q), int(ref), float(score)) for q, ref, score in (row.split() for row in rows)]
    return float(preprocessing), float(classification), int(comparisons), winners


def classify(paths: list[Path], query_count: int, method: str, workers: int, work: Path) -> dict:
    if method not in METHODS or not 0 < query_count < len(paths) or workers < 1:
        raise ValueError("invalid trial method or dimensions")
    with tempfile.TemporaryDirectory(dir=work) as directory:
        scratch = Path(directory)
        if method == "levassor":
            result = _levassor(paths, query_count, workers, scratch)
        else:
            result = _parse(_native(paths, query_count, TRIMS[method], workers, scratch))
    preprocessing, classification, comparisons, winners = result
    references = len(paths) - query_count
    if not all(math.isfinite(t) and t >= 0 for t in (preprocessing, classification)):
        raise ValueError("invalid trial timing")
    if len(winners) != query_count or comparisons != query_count * references:
        raise ValueError("incomplete trial")
    predictions = []
    for index, (q, ref, score) in enumerate(winners):
        if q != index or not 0 <= ref < references or not 0 <= score <= 1:
            raise ValueError("invalid trial prediction")
        predictions.append(
            {
                "query": q,
                "reference": ref,
                "distance": score,
                "truth": corpus.label(paths[q].name),
                "prediction": corpus.label(paths[query_count + ref].name),
            }
        )
    return {
        "preprocessing_s": preprocessing,
        "classification_s": classification,
        "comparisons": comparisons,
        "predictions": predictions,
        "correct": sum(p["truth"] == p["prediction"] for p in predictions),
    }


def _cpu_model() -> str:
    if sys.platform == "linux":
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.partition(":")[2].strip()
    if sys.platform == "darwin":
        return subprocess.check_output(
            ["sysctl", "-n", "machdep.cpu.brand_string"], text=True
        ).strip()
    return platform.processor() or platform.machine()


def run_trial(
    method: str, seed: int, work: Path, workers: int, scratch: Path | None = None,
) -> dict:
    if method not in METHODS or seed not in corpus.SEEDS or not 1 <= workers <= available_workers():
        raise ValueError("invalid t5 trial parameters")
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=_SOURCE,
        text=True,
    ).strip()
    versions = {"python": platform.python_version()}
    if method == "levassor":
        versions["levassor"] = version("levassor-measure")
    else:
        versions["compiler"] = subprocess.check_output(
            ["g++", "--version"], text=True
        ).splitlines()[0]
        versions["encoding"] = "lowercase hex"
    with tempfile.TemporaryDirectory(dir=scratch or work) as directory:
        root = Path(directory) / "corpus"
        names = corpus.extract_verified_zip(work / "t5.zip", root)
        manifest = corpus.read_manifest(work / "manifests" / f"{seed}.json", names, seed)
        digest = manifest.pop("digest")
        if tuple(len(manifest[key]) for key in ("queries", "references", "unused")) != (
            450,
            4000,
            7,
        ):
            raise ValueError("unexpected t5 manifest dimensions")
        paths = [root / name for name in manifest["queries"] + manifest["references"]]
        result = classify(paths, 450, method, workers, Path(directory))
    peak = max(
        resource.getrusage(who).ru_maxrss
        for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    )
    peak_mib = peak / (1024**2 if sys.platform == "darwin" else 1024)
    print(
        f"t5 {method} seed={seed} preprocessing_s={result['preprocessing_s']} "
        f"classification_s={result['classification_s']} peak_process_rss_mib={peak_mib:.1f}",
        file=sys.stderr,
        flush=True,
    )
    return {
        **result,
        "method": method,
        "seed": seed,
        "revision": revision,
        "corpus_sha1": corpus.ZIP_SHA1,
        "manifest": manifest,
        "manifest_sha256": digest,
        "workers": workers,
        "cpu_model": _cpu_model(),
        "versions": versions,
    }
