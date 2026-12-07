from pathlib import Path

import pytest

from pure_random_filter import filter_paths
from pure_random_filter.cli import main


def test_reproducible_trace_and_stop(tmp_path, capsys):
    paths = [tmp_path / name for name in "edcba"]
    for path in paths:
        path.touch()
    stops = set()
    for seed in range(25):
        full = filter_paths(paths, seed=seed, dont_stop=True)
        short = filter_paths(paths[::-1], seed=seed)
        stops.add(short.stop_count)
        assert short.steps == full.steps[:len(short.steps)]
        assert len(short.kept) == short.stop_count == full.stop_count
        assert [s.remaining_count for s in full.steps] == [5, 4, 3, 2]
        assert all(set(b.remaining) < set(a.remaining) for a, b in zip(full.steps, full.steps[1:]))
        moved = filter_paths([Path("/elsewhere") / p.name for p in paths], seed=seed, dont_stop=True)
        assert [[p.name for p in s.remaining] for s in moved.steps] == [
            [p.name for p in s.remaining] for s in full.steps]
    assert stops == {2, 3, 4, 5}
    assert main(["--seed", str(seed), "--dont-stop", str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines() == list(map(str, full.kept))
    assert len(filter_paths(paths[:2]).kept) == 2
    with pytest.raises(ValueError):
        filter_paths(paths[:1])
