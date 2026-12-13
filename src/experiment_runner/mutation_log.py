"""Append per-job mutation diagnostics independently of experiment results."""

import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic_ns


@dataclass
class MutationLog:
    path: Path
    experiment: str
    job: str
    seed: int
    _context: dict = field(default_factory=dict, init=False)

    def event(self, name: str, **fields) -> None:
        """Record summary fields only. Leave source and tool output in scratch files."""
        row = {
            **self._context,
            **fields,
            "time": datetime.now(UTC).isoformat(),
            "experiment": self.experiment,
            "job": self.job,
            "seed": self.seed,
            "event": name,
        }
        for key in ("source", "stdout", "stderr", "output", "compiler_output"):
            row.pop(key, None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")

        keys = ("file", "location", "mutant", "elapsed_ms", "reason")
        if name in ("execution", "totals"):
            keys += ("total", "reasons", "mutants", "all_design_timeouts", "labels", "files", "detected")
        elif name in ("pool", "subsets"):
            keys += ("eligible", "sizes")
        details = " ".join(f"{key}={row[key]}" for key in keys if key in row)
        if name == "totals" and row.get("mutants") and row.get("all_design_timeouts") == row["mutants"]:
            details += " WARNING: All mutants timed out on every design."
        with suppress(OSError, ValueError):  # stderr may have closed during the stage
            print(f"[{self.job}] {row.get('stage', '')} {name} {details}".rstrip(),
                  file=sys.stderr, flush=True)

    @contextmanager
    def stage(self, name: str, **fields) -> Iterator[None]:
        previous = self._context
        self._context = {**previous, **fields, "stage": name}
        try:
            self.event("start")
            start = monotonic_ns()
            try:
                yield
            except BaseException as exc:
                reason = str(exc).partition("\n")[0][:240] or type(exc).__name__
                elapsed_ms = (monotonic_ns() - start) // 1_000_000
                try:
                    self.event("failed", reason=reason, elapsed_ms=elapsed_ms)
                except OSError as log_error:
                    exc.add_note(f"Could not record stage failure: {log_error}")
                raise
            else:
                self.event("finished", elapsed_ms=(monotonic_ns() - start) // 1_000_000)
        finally:
            self._context = previous
