"""Read measurement step durations without storing state between runs."""

import json
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from http.client import HTTPException
from statistics import median
from typing import Protocol
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

HISTORY_DEPTH = 5
RUN_LIMIT = 20
STEP_PREFIX = "Measure "


class HistorySource(Protocol):
    def runs(self) -> Iterable[list[dict]]:
        """Yield complete lists of jobs, newest workflow run first."""
        ...


@dataclass(frozen=True)
class GitHubHistory:
    repository: str
    workflow: str
    branch: str
    run_number: int
    fetch: Callable[[str], dict]

    def _pages(self, path, key, **params):
        page = 1
        while True:
            query = urlencode(dict(params, per_page=100, page=page))
            entries = self.fetch(f"/repos/{self.repository}/actions/{path}?{query}")[key]
            yield from entries
            if len(entries) < 100:
                return
            page += 1

    def runs(self):
        workflow = quote(self.workflow, safe="")
        runs = self._pages(f"workflows/{workflow}/runs", "workflow_runs",
                           branch=self.branch, status="completed")
        remaining = RUN_LIMIT
        for run in runs:
            if (run["head_branch"] != self.branch or run["status"] != "completed"
                    or run["run_number"] >= self.run_number):
                continue
            # Never sample an attempt that may have restored a previous checkpoint.
            yield list(self._pages(f"runs/{run['id']}/attempts/1/jobs", "jobs"))
            remaining -= 1
            if not remaining:
                return


def _observations(jobs, ids):
    observations = defaultdict(list)
    for job in jobs:
        for step in job.get("steps", []):
            name = step.get("name", "")
            if (step.get("status") != "completed" or step.get("conclusion") != "success"
                    or not name.startswith(STEP_PREFIX)):
                continue
            key = name[len(STEP_PREFIX):]
            if key not in ids:
                continue
            try:
                elapsed = datetime.fromisoformat(step["completed_at"]) - datetime.fromisoformat(step["started_at"])
            except (KeyError, ValueError, TypeError):
                continue
            if elapsed.total_seconds() >= 0:
                observations[key].append(elapsed.total_seconds())
    return {key: median(values) for key, values in observations.items()}


def estimates_for(ids: set[str], source: HistorySource) -> dict[str, float]:
    pending = set(ids)
    if not pending:
        return {}
    samples = defaultdict(list)
    try:
        for jobs in source.runs():
            for key, duration in _observations(jobs, pending).items():
                samples[key].append(duration)
                if len(samples[key]) == HISTORY_DEPTH:
                    pending.remove(key)
            if not pending:
                break
    except (OSError, HTTPException, KeyError, TypeError, ValueError) as error:
        print(f"warning: incomplete GitHub history ({type(error).__name__}), using available samples",
              file=sys.stderr)
    return {key: median(values) for key, values in samples.items()}


def github_estimates(ids: set[str], env: Mapping[str, str]) -> dict[str, float]:
    """Read the calling workflow's history only when explicitly requested."""
    required = ("GITHUB_TOKEN", "GITHUB_REPOSITORY", "GITHUB_REF_NAME", "GITHUB_RUN_NUMBER",
                "GITHUB_WORKFLOW_REF")
    if not all(env.get(key) for key in required):
        print("warning: missing GitHub context, using default durations", file=sys.stderr)
        return {}

    def fetch(path):
        request = Request(env.get("GITHUB_API_URL", "https://api.github.com") + path, headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {env['GITHUB_TOKEN']}",
        })
        with urlopen(request, timeout=10) as response:
            return json.load(response)

    workflow = env["GITHUB_WORKFLOW_REF"].split("@", 1)[0].rsplit("/", 1)[-1]
    source = GitHubHistory(env["GITHUB_REPOSITORY"], workflow, env["GITHUB_REF_NAME"],
                           int(env["GITHUB_RUN_NUMBER"]), fetch)
    return estimates_for(ids, source)
