"""Explicit preparation. Never calls an LLM."""

import argparse
from pathlib import Path

from .evidence import embeddings, load


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-manifest", action="store_true")
    parser.add_argument("--seed", type=int, default=2025)
    args = parser.parse_args()
    pools = load(Path.cwd(), args.seed, write_manifest=args.write_manifest)
    print(len(pools), "verified tasks", flush=True)
    embeddings(pools, Path("output/36_bbh_failure_discovery/embeddings"))


if __name__ == "__main__":
    main()
