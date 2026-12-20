"""Local and CI entry points for the dedicated t5 experiment."""

import argparse
import json
import tempfile
from pathlib import Path

from experiment_runner import timeout
from experiment_runner.config import T5_TYPE, ConfigError, Experiment
from experiment_runner.measurements import Measurement
from experiment_runner.results import cell_path, write_cell

from . import trial
from .corpus import SEEDS, prepare


def jobs(exp: Experiment, pilot: bool) -> list[dict]:
    if exp.disable_reason is not None and not pilot:
        return []
    seeds = (0,) if pilot else SEEDS
    return [{"method": method, "seed": seed} for seed in seeds for method in trial.METHODS]


def execute(args: argparse.Namespace, exp: Experiment, root: Path) -> int:
    if exp.type != T5_TYPE:
        raise ConfigError(f"{exp.id} is not a t5 classification experiment")
    if args.command == "t5-matrix":
        if args.with_pilot:
            rows = [dict(row, mode="pilot") for row in jobs(exp, pilot=True)]
            rows.extend(dict(row, mode="full") for row in jobs(exp, pilot=False))
        else:
            rows = jobs(exp, args.pilot)
        print(json.dumps({"include": rows}, separators=(",", ":")))
        return 0
    if args.command == "t5-prepare":
        source = args.source if "://" in args.source else str(root / args.source)
        prepare(source, root / args.work)
        return 0

    method, seed = args.method, args.seed
    if method not in trial.METHODS:
        raise ConfigError(f"invalid t5 method: {method}")
    if seed not in SEEDS:
        raise ConfigError(f"invalid t5 seed: {seed}")
    if args.pilot and seed != 0:
        raise ConfigError("t5 pilot requires seed 0")
    if exp.disable_reason is not None and not args.pilot:
        raise ConfigError(f"{exp.id} is disabled: {exp.disable_reason}")
    measurement = Measurement(f"{exp.id}.{method}.seed-{seed}", ("t5",), (method,), seed)
    directory = root / args.results_dir
    cell_path(directory, exp, measurement, "t5", method).unlink(missing_ok=True)
    work = root / args.work
    # SIGKILL bypasses the worker's cleanup, so the parent owns its scratch tree.
    with tempfile.TemporaryDirectory(dir=work) as scratch:
        payload = timeout.call_timed(
            trial.run_trial, (method, seed, work, trial.available_workers(), Path(scratch)),
            raise_errors=True,
        )
    if payload is None:
        raise TimeoutError(f"t5 trial timed out: {method}, seed {seed}")
    write_cell(directory, exp, measurement, "t5", method, payload)
    return 0
