"""Explicit preparation. Never calls an LLM."""

import argparse
from pathlib import Path

from .evidence import embeddings, load


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    pools = load(Path.cwd())
    print(len(pools), "verified tasks", flush=True)
    embeddings(pools, Path("output/36_bbh_failure_discovery/embeddings"))


if __name__ == "__main__":
    main()
