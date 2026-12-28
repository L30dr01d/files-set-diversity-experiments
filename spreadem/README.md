# SpreadEm

Install from this directory with `pip install ./spreadem` from the parent repository. The package has no runtime dependencies.

Pass one row per planned job. Each row needs a unique string ID and can carry JSON-compatible metadata for the worker.

```python
import json
from spreadem import build_matrix

print(json.dumps(build_matrix([{"id": "batch-1", "sample": "example"}])))
```

Use the resulting JSON as a GitHub Actions matrix through `fromJSON`. An empty plan yields an empty include list. More than 256 jobs raises `ValueError` before scheduling.

## Schedule work before building the matrix

`pack(items, estimates)` accepts a sequence of `Item(group, id)` and duration estimates in seconds keyed by ID. Each returned `Batch` contains one group, ordered IDs and their estimated total seconds. An ID can occur once per group. Groups share estimates but never jobs.

SpreadEm sorts each group by decreasing duration then ID. It places each item in the first batch with room for it. The bounds are 12 steps and 3,600 estimated seconds. Longer items run alone. Unknown items receive 1,800 seconds. Validate the resulting job rows with `build_matrix` after packing.

## Use GitHub Actions timing history

`spreadem.history.github_estimates(ids, os.environ)` expects the caller's GitHub Actions environment and a `GITHUB_TOKEN` with `actions: read`. Name each timed step `Measure <id>`. The planner reads first-attempt step timestamps from up to 20 earlier completed workflow runs on this branch. It takes the median within a run, then the median across up to five recent successful observations. Pass the returned mapping to `pack`. If history is unavailable, the planner warns on stderr and keeps any complete samples.
