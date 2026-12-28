#!/usr/bin/env bash
set -euo pipefail

monitor=()
if [[ "$EXPERIMENT_TYPE" == coverage_with_filter* ]]; then
  monitor=(bash tools/monitor-resources.sh)
fi
"${monitor[@]}" uv run --locked --extra fastr python -m experiment_runner worker "$EXPERIMENT_ID" \
  --measurement-id "$MEASUREMENT_ID" --results-dir results
