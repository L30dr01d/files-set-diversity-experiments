"""Translate independent experiment invocations into SpreadEm groups."""

import json
import os
from collections.abc import Mapping, Sequence
from hashlib import sha256

from spreadem import Item, build_matrix, pack
from spreadem.history import github_estimates

from .config import DEDICATED_TYPES, TIMING_TYPE, ConfigError, Experiment
from .measurements import measurement_index


def matrix_payload(experiments: Sequence[Experiment], ids=None, *,
                   estimates: Mapping[str, float] | None = None, history=False) -> dict:
    by_id = {exp.id: exp for exp in experiments}
    if ids is None:
        ids = list(by_id)
    if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
        raise ConfigError("expected a list of experiment IDs")
    if len(set(ids)) != len(ids):
        raise ConfigError("duplicate experiment ID")
    groups = {}
    for exp_id in ids:
        if exp_id not in by_id:
            raise ConfigError(f"unknown experiment: {exp_id}")
        exp = by_id[exp_id]
        if exp.disable_reason is None and exp.type not in DEDICATED_TYPES:
            groups[exp_id] = measurement_index(exp)

    items = [Item(group, key) for group, jobs in groups.items() for key in jobs]
    if history:
        estimates = github_estimates({item.id for item in items}, os.environ)
    rows = []
    for batch in pack(items, estimates or {}):
        exp = by_id[batch.group]
        jobs = groups[batch.group]
        needs_analyzers = exp.type.startswith(("coverage_", "issues_after_filter_")) or (
            exp.type == TIMING_TYPE and any("fast" in jobs[key].columns for key in batch.ids)
        )
        digest = sha256(json.dumps(batch.ids).encode()).hexdigest()[:16]
        rows.append(dict(id=f"{exp.id}-batch-{digest}", experiment_id=exp.id, type=exp.type,
                         slots=list(batch.ids), seconds=batch.seconds, needs_analyzers=needs_analyzers))
    if len(rows) > 256:
        raise ConfigError(f"{len(rows)} batches exceed GitHub's 256-job limit. Split workflow group {ids}")
    return build_matrix(rows)
