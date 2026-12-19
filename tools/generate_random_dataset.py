"""Generate numbered binary files with independent random sizes from 1 to 10 KiB.

Usage:
    python tools/generate_random_dataset.py --output-dir datasets/075_pure_random_100 --count 100
"""

import argparse
import os
import random
from pathlib import Path


def generate_random_dataset(output_dir: Path, count: int) -> None:
    if count < 1:
        raise ValueError("count must be positive")

    output_dir.mkdir(parents=True, exist_ok=False)
    for index in range(1, count + 1):
        size = random.randint(1024, 10 * 1024)
        (output_dir / f"{index}.bin").write_bytes(os.urandom(size))


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate random binary files of 1–10 KiB each.")
    parser.add_argument("--output-dir", type=Path, required=True, help="New dataset directory")
    parser.add_argument("--count", type=int, required=True, help="Number of files to generate")
    args = parser.parse_args()

    try:
        generate_random_dataset(args.output_dir, args.count)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"Generated {args.count} files in {args.output_dir}")


if __name__ == "__main__":
    main()
