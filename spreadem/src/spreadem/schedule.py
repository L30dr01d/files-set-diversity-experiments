"""First-fit decreasing over opaque work items, independently per group."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import isfinite

MAX_STEPS = 12
TARGET_SECONDS = 3600
DEFAULT_SECONDS = 1800


@dataclass(frozen=True)
class Item:
    group: str
    id: str


@dataclass(frozen=True)
class Batch:
    group: str
    ids: tuple[str, ...]
    seconds: float


def pack(items: Sequence[Item], estimates: Mapping[str, float]) -> list[Batch]:
    groups: dict[str, dict[str, float]] = defaultdict(dict)
    for item in items:
        if not all(isinstance(s, str) and s.strip() for s in (item.group, item.id)):
            raise ValueError(f"invalid group or item ID: {item!r}")
        if item.id in groups[item.group]:
            raise ValueError(f"duplicate item: {item!r}")
        seconds = estimates.get(item.id, DEFAULT_SECONDS)
        if type(seconds) not in (int, float) or not isfinite(seconds) or seconds < 0:
            raise ValueError(f"invalid duration for {item.id}: {seconds!r}")
        groups[item.group][item.id] = seconds

    result = []
    for group, durations in sorted(groups.items()):
        batches: list[Batch] = []
        for key, seconds in sorted(durations.items(), key=lambda pair: (-pair[1], pair[0])):
            for index, batch in enumerate(batches):
                total = batch.seconds + seconds
                if len(batch.ids) < MAX_STEPS and total <= TARGET_SECONDS:
                    batches[index] = Batch(group, (*batch.ids, key), total)
                    break
            else:
                batches.append(Batch(group, (key,), seconds))
        result.extend(batches)
    return result
