"""Parallelize independent pools while reusing task-local pair calculations."""

import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from random import Random

import numpy as np
from art_filter import select
from art_filter.distances import METRICS, prepare

from .analysis import score
from .baselines import tsdm
from .evidence import Pool, embeddings, load
from .storage import configurations, metadata, reusable, save, seed_for, validate


def run_task(pool: Pool, vectors: Path, seed: int) -> dict:
    result = metadata(pool, vectors, seed)
    ids = result["ids"]
    matrix = np.load(vectors)
    if matrix.shape != (len(ids), 384) or not np.isfinite(matrix).all():
        raise ValueError(f"invalid embeddings for {pool.task}")
    features = dict(zip(ids, matrix, strict=True))
    distances = {m: prepare(pool.items, m, vectors=features) for m in METRICS}
    failed = set(result["failed"])
    rows = []
    for method, references, k, rep in configurations():
        draw = seed_for(seed, pool.task, rep)
        if method == "tsdm":
            order = tsdm(pool.items)
        elif method == "random":
            order = Random(draw).sample(ids, len(ids))
        else:
            labels = pool.ratios if references == "selective" else None
            order = list(
                select(
                    ids,
                    distances[method],
                    references=references,
                    candidate_size=k,
                    labels=labels,
                    seed=draw,
                )
            )
        apfd, counts = score(order, failed)
        rows.append(
            dict(
                method=method,
                references=references,
                candidate_size=k,
                repetition=rep,
                seed=draw,
                order=order,
                apfd=apfd,
                counts=counts,
            )
        )
    return dict(result, rows=rows)


def distribute(fn, jobs, workers):
    if workers == 1:
        yield from map(fn, jobs)
        return
    names = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")
    previous = {k: os.environ.get(k) for k in names}
    try:
        os.environ.update(dict.fromkeys(names, "1"))
        with ProcessPoolExecutor(
            workers, mp_context=multiprocessing.get_context("spawn")
        ) as executor:
            futures = [executor.submit(fn, j) for j in jobs]
            try:
                for future in as_completed(futures):
                    yield future.result()
            finally:
                for f in futures:
                    f.cancel()
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _job(args):
    return run_task(*args)


def execute(root: Path, results: Path, seed: int, workers: int | None = None) -> None:
    if workers is None:
        workers = min(8, getattr(os, "process_cpu_count", os.cpu_count)() or 1)
    if workers < 1:
        raise ValueError("workers must be positive")
    pools = load(root)
    paths = embeddings(pools, results.parent / "embeddings")
    results.mkdir(parents=True, exist_ok=True)
    jobs, expected = [], {}
    for pool in pools:
        args = pool, paths[pool.task], seed
        expected[pool.task] = metadata(*args)
        if not reusable(results / f"{pool.task}.json", expected[pool.task]):
            jobs.append(args)

    # TSDm compresses almost the whole remaining pool for each elimination candidate.
    def estimated_work(job):
        items = job[0].items
        return len(items) ** 2 * sum(map(len, items.values()))

    jobs.sort(key=estimated_work, reverse=True)
    workers = min(workers, len(jobs))
    print(f"{len(jobs)} pending tasks, {workers} workers", flush=True)
    if jobs:
        for data in distribute(_job, jobs, workers):
            validate(data)
            save(results / (data["task"] + ".json"), data)
            print("Completed", data["task"], flush=True)
    save(results / "manifest.json", dict(sorted(expected.items())))
