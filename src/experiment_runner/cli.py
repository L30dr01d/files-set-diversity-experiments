from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from experiment_runner.batching import matrix_payload
from experiment_runner.config import (
    BBH_TYPE, DEDICATED_TYPES, REPEATED_RANDOM_TYPES, T5_TYPE, ConfigError, Experiment, load_config,
)
from experiment_runner.plotly_figures import render, render_job_preview
from experiment_runner.measurements import ci_measurements, measurement_index, measurements
from experiment_runner.results import cell_path, validate_payload, write_cell
from experiment_runner.worker import completed_slots, run_worker

MUTATION_STAGES = ("baseline", "filter", "gather", "prepare", "execute", "aggregate")


def _mutation_jobs(name):
    from .mutation_filters import FILTER_JOBS
    from .mutation_pipeline import SAMPLE_SIZE

    if name == "filter":
        return tuple(FILTER_JOBS)
    if name == "execute":
        return tuple(map(str, range(SAMPLE_SIZE)))
    return ("",)


def _mutation_stage(name, exp, work, job, root):
    from .mutation_pipeline import stage

    # Invalidate the published checkpoint before retrying any upstream stage.
    results = work / "results"
    measurement, = measurements(exp)
    cell_path(results, exp, measurement, exp.datasets[0], "mutations").unlink(missing_ok=True)
    stage(name, exp, work, job, root=root)
    if name == "aggregate":
        payload = json.loads((work / "payload.json").read_text())
        validate_payload(exp, "mutations", payload)
        write_cell(results, exp, measurement, exp.datasets[0], "mutations", payload)
        return payload


def run_mutations(exp: Experiment, work: Path, *, root: Path = Path(".")) -> dict:
    for name in MUTATION_STAGES:
        for job in _mutation_jobs(name):
            payload = _mutation_stage(name, exp, work, job, root)
            if payload is not None:
                return payload
    raise RuntimeError("mutation campaign did not produce an aggregate")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="experiment_runner")
    sub = parser.add_subparsers(dest="command")
    schedule = sub.add_parser("matrix")
    schedule.add_argument("--ids", metavar="JSON")
    schedule.add_argument("--github-history", action="store_true")
    run = sub.add_parser("run")
    run.add_argument("experiment_id")
    run.add_argument("--workers", type=int, help="BBH process limit")
    matrix = sub.add_parser("mutation-matrix")
    matrix.add_argument("experiment_id")
    matrix.add_argument("stage", choices=("filter", "execute"))
    stage = sub.add_parser("mutation-stage")
    stage.add_argument("experiment_id")
    stage.add_argument("stage", choices=MUTATION_STAGES)
    stage.add_argument("--work", type=Path, required=True)
    stage.add_argument("--job", default="")
    t5_matrix = sub.add_parser("t5-matrix")
    t5_matrix.add_argument("experiment_id")
    t5_modes = t5_matrix.add_mutually_exclusive_group()
    t5_modes.add_argument("--pilot", action="store_true", help="Only the four seed-0 pilots")
    t5_modes.add_argument("--with-pilot", action="store_true", help="Always include pilots alongside enabled full trials")
    t5_prepare = sub.add_parser("t5-prepare")
    t5_prepare.add_argument("experiment_id")
    t5_prepare.add_argument("--source", required=True)
    t5_prepare.add_argument("--work", type=Path, required=True)
    t5_trial = sub.add_parser("t5-trial")
    t5_trial.add_argument("experiment_id")
    t5_trial.add_argument("--method", required=True)
    t5_trial.add_argument("--seed", type=int, required=True)
    t5_trial.add_argument("--work", type=Path, required=True)
    t5_trial.add_argument("--results-dir", type=Path, required=True)
    t5_trial.add_argument("--pilot", action="store_true")
    worker = sub.add_parser("worker")
    worker.add_argument("job_id")
    worker.add_argument("--measurement-id")
    restored = sub.add_parser("completed-slots")
    restored.add_argument("experiment_id")
    restored.add_argument("--slots", required=True)
    restored.add_argument("--results-dir", type=Path, required=True)
    worker.add_argument("--results-dir", type=Path, required=True)
    aggregate = sub.add_parser("aggregate")
    aggregate.add_argument("--batch-ids", action="append", metavar="JSON")
    aggregate.add_argument("--results-dir", type=Path, required=True)
    aggregate.add_argument("--output-dir", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None, *, root: Path | None = None) -> int:
    root = root or Path.cwd()
    args = _parser().parse_args(argv)
    try:
        experiments = load_config(root)
        if args.command == "completed-slots":
            exp = next(e for e in experiments if e.id == args.experiment_id)
            print(json.dumps(completed_slots(exp, json.loads(args.slots), root, args.results_dir)))
            return 0
        if args.command == "worker":
            exp_id = args.job_id.partition(".")[0]
            exp = next((e for e in experiments if e.id == exp_id and not e.disable_reason), None)
            if exp is not None and exp.type not in DEDICATED_TYPES:
                if args.measurement_id is not None:
                    job = measurement_index(exp).get(args.measurement_id)
                    if job is None or args.job_id != exp.id:
                        raise ConfigError(f"unknown measurement: {args.measurement_id}")
                    args.results_dir.mkdir(parents=True, exist_ok=True)
                    try:
                        run_worker(exp, job, root, args.results_dir, strict=True)
                    finally:
                        render_job_preview(exp, job, args.results_dir)
                    return 0
                if args.job_id == exp.id and not exp.parallelize:
                    for job in measurements(exp):
                        run_worker(exp, job, root, args.results_dir)
                    render_job_preview(exp, None, args.results_dir)
                    return 0
                split = ".seed-" in args.job_id or (exp.type == "coverage_with_filter_fast" and exp.parallelize)
                jobs = ci_measurements(exp) if split else measurements(exp)
                for job in jobs:
                    if job.id == args.job_id:
                        run_worker(exp, job, root, args.results_dir)
                        render_job_preview(exp, job, args.results_dir)
                        return 0
            raise ConfigError(f"unknown measurement: {args.job_id}")
        if args.command == "aggregate":
            active = set()
            for raw in args.batch_ids or ():
                if not raw:
                    raise ConfigError("missing active batch IDs")
                group = json.loads(raw)
                if not isinstance(group, list) or not all(isinstance(key, str) and key for key in group):
                    raise ConfigError("invalid active batch IDs")
                active.update(group)
            for exp in experiments:
                if exp.disable_reason is not None:
                    continue
                if exp.type == BBH_TYPE:
                    source = args.results_dir / exp.id / "results"
                    if source.is_dir():
                        from .bbh.report import render as render_bbh
                        render_bbh(source, args.output_dir / exp.id, exp.options["seed"])
                elif exp.type == T5_TYPE:
                    from experiment_runner.t5.report import render_table

                    render_table(exp, args.results_dir, args.output_dir)
                elif args.batch_ids and exp.type not in DEDICATED_TYPES:
                    render(exp, args.results_dir, args.output_dir, batch_ids=active)
                else:
                    render(exp, args.results_dir, args.output_dir)
            return 0
        if args.command == "matrix":
            ids = None
            if args.ids is not None:
                ids = json.loads(args.ids)
                if not isinstance(ids, list):
                    raise ConfigError("--ids requires a JSON list of experiment IDs")
            print(json.dumps(matrix_payload(experiments, ids, history=args.github_history), separators=(",", ":")))
            return 0
        match = next((exp for exp in experiments if exp.id == args.experiment_id), None)
        if match is None:
            raise ConfigError(f"unknown id: {args.experiment_id}")
        if args.command in ("t5-matrix", "t5-prepare", "t5-trial"):
            from .t5.commands import execute

            return execute(args, match, root)
        if args.command in ("mutation-stage", "mutation-matrix"):
            if match.type != "mutations":
                raise ConfigError(f"{match.id} is not a mutations experiment")
            if args.command == "mutation-matrix":
                from spreadem import build_matrix

                jobs = () if match.disable_reason else _mutation_jobs(args.stage)
                print(json.dumps(build_matrix([{"id": job} for job in jobs]), separators=(",", ":")))
            elif not match.disable_reason:
                _mutation_stage(args.stage, match, args.work.resolve(), args.job, root)
            return 0
        if match.type == BBH_TYPE:
            from .bbh.run import execute as execute_bbh
            from .bbh.report import render as render_bbh
            if args.workers is not None and args.workers < 1:
                raise ConfigError("workers must be positive")
            output = root / "output" / match.id
            execute_bbh(root, output / "results", match.options["seed"], args.workers)
            render_bbh(output / "results", output, match.options["seed"])
            return 0
        if args.workers is not None:
            raise ConfigError("--workers applies only to BBH")
        if match.type == "mutations":
            work = root / "output" / match.id
            run_mutations(match, work, root=root)
            render(match, work / "results", root / "output")
            return 0
        if match.type == T5_TYPE:
            raise ConfigError(f"{match.id} requires t5-trial")
        with TemporaryDirectory() as tmp:
            directory = root / "output" / "results" if match.type in REPEATED_RANDOM_TYPES else Path(tmp)
            for job in measurements(match):
                run_worker(match, job, root, directory)
            render(match, directory, root / "output")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
