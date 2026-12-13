#!/usr/bin/env bash
set -eu
(
    sleeper=
    trap 'if [[ -n "$sleeper" ]]; then kill "$sleeper" 2>/dev/null || true; fi; exit 0' TERM
    while true; do
        echo "Resource usage (free -m, df -h)"
        free -m
        df -h
        sleep 60 &
        sleeper=$!
        wait "$sleeper"
    done
) &
diagnostics_pid=$!
trap 'kill "$diagnostics_pid" 2>/dev/null || true; wait "$diagnostics_pid" 2>/dev/null || true' EXIT
"$@"
