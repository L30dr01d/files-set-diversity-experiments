"""Write compact GitHub summaries from the current job's mutation logs."""

import json
import sys
from html import escape
from pathlib import Path


def summarize(row):
    event = row["event"]
    job = row["job"]
    if event == "failed":
        print(f"- {job} failed in {row['stage']} after {row['elapsed_ms']} ms — "
              f"{escape(row['reason'])}")
    elif event == "finished" and job.split("-")[0] == row["stage"]:
        print(f"- {job} finished in {row['elapsed_ms']} ms")
    elif event == "pool":
        print(f"- Eligible mutants — {row['eligible']}")
    elif event == "subsets":
        print("- Files retained — " + ", ".join(f"{k} {v}" for k, v in row["sizes"].items()))
    elif event in ("totals", "execution"):
        timeouts = row["reasons"].get("timeout", 0)
        print(f"- {job} timeouts — {timeouts}/{row['total']} ({timeouts / row['total']:.2%})")
        if event == "totals":
            print("\n| Set | Files | Detected |\n|---|---:|---:|")
            for label, files, count in zip(row["labels"], row["files"], row["detected"], strict=True):
                print(f"| {label} | {files} | {count} |")
            print()


if __name__ == "__main__":
    for path in sorted(Path(sys.argv[1]).rglob("*.jsonl")):
        with path.open() as stream:
            for line in stream:
                summarize(json.loads(line))
