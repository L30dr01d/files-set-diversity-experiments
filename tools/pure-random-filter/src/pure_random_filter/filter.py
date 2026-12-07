from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from random import Random


@dataclass(frozen=True)
class FilterStep:
    remaining: tuple[Path, ...]

    @property
    def remaining_count(self) -> int:
        return len(self.remaining)


@dataclass
class FilterResult:
    kept: list[Path]
    steps: list[FilterStep]
    stop_count: int


def filter_paths(paths: Sequence[Path], *, seed: int | None = None,
                 dont_stop: bool = False) -> FilterResult:
    # Keep lexical dataset names, including symlinks, in the draw.
    current = [p.absolute() for p in sorted(paths, key=lambda p: p.absolute().as_posix())]
    if len(current) < 2:
        raise ValueError("need at least 2 files")
    rng = Random(seed)
    stop_count = rng.randint(2, len(current))
    target = 2 if dont_stop else stop_count
    steps = [FilterStep(tuple(current))]
    while len(current) > target:
        current.pop(rng.randrange(len(current)))
        steps.append(FilterStep(tuple(current)))
    return FilterResult(current, steps, stop_count)


def filter_dir(files_dir: Path, *, seed: int | None = None,
               dont_stop: bool = False) -> FilterResult:
    paths = [p for p in files_dir.iterdir() if p.is_file()]
    return filter_paths(paths, seed=seed, dont_stop=dont_stop)
