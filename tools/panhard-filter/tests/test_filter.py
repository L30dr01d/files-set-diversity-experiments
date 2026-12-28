import stat
import subprocess
from pathlib import Path

import pytest

from panhard_filter.cli import main
from panhard_filter.filter import filter_dir, filter_paths

ROOT = Path(__file__).resolve().parents[3]
REAL = ROOT / "tools/panhard-filter/src/panhard_filter/panhard-xz"
DATASET = ROOT / "datasets/007_algos_java_5_tasks_10_variants_50"


def _script(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "fake-panhard"
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def _fake(tmp_path: Path) -> Path:
    # Scores by file count. Importance is the trailing integer in the name.
    return _script(
        tmp_path,
        """#!/bin/sh
if [ "$1" = "--verbose" ]; then shift; fi
n=0
for f in "$@"; do n=$((n + 1)); done
echo "scale=10; $n / 10" | bc
for f in "$@"; do
  echo "dpi 1 rni 1 $f" >&2
done
echo "residual 0.125" >&2
""",
    )


def test_stops_when_diversity_drops(tmp_path: Path):
    folder = tmp_path / "data"
    folder.mkdir()
    for name in ("a_3", "b_1", "c_2", "d_9"):
        (folder / name).write_text(name)
    # fake score is count/10, so it never drops. Use a script that drops at 3.
    script = _script(
        tmp_path,
        """#!/bin/sh
if [ "$1" = "--verbose" ]; then shift; fi
n=0
for f in "$@"; do n=$((n + 1)); done
if [ "$n" -le 3 ]; then echo "0.1"; else echo "0.$n"; fi
for f in "$@"; do echo "dpi 1 rni 1 $f" >&2; done
echo "residual 0.125" >&2
""",
    )
    result = filter_dir(folder, ranking="dpi", script=script)
    assert result.stop_count == 3
    assert len(result.kept) == 3
    assert [step.remaining_count for step in result.steps] == [4, 3]


def test_dont_stop_filters_to_two_and_keeps_stop_count(tmp_path: Path):
    folder = tmp_path / "data"
    folder.mkdir()
    for name in ("a", "b", "c", "d"):
        (folder / name).write_text(name)
    script = _script(
        tmp_path,
        """#!/bin/sh
if [ "$1" = "--verbose" ]; then shift; fi
n=0
for f in "$@"; do n=$((n + 1)); done
if [ "$n" -le 3 ]; then echo "0.1"; else echo "0.$n"; fi
for f in "$@"; do echo "dpi 1 rni 1 $f" >&2; done
echo "residual 0.125" >&2
""",
    )
    result = filter_dir(folder, ranking="dpi", dont_stop=True, script=script)
    assert result.stop_count == 3
    assert [step.remaining_count for step in result.steps] == [4, 3, 2]
    assert len(result.kept) == 3


def test_equal_score_is_not_a_drop_and_ends_at_two(tmp_path: Path):
    folder = tmp_path / "data"
    folder.mkdir()
    for name in ("a", "b", "c"):
        (folder / name).write_text(name)
    script = _fake(tmp_path)
    result = filter_dir(folder, ranking="dpi", script=script)
    assert result.stop_count == 2
    assert [step.remaining_count for step in result.steps] == [3, 2]


@pytest.mark.parametrize("ranking", ["dpi", "rni"])
def test_seeded_ties(tmp_path: Path, ranking):
    files = []
    for name in ("b", "a", "c"):
        path = tmp_path / name
        path.write_text(name)
        files.append(path.resolve())
    script = _script(
        tmp_path,
        """#!/bin/sh
if [ "$1" = "--verbose" ]; then shift; fi
echo 0.5
for f in "$@"; do echo "dpi 0.2 rni 0.2 $f" >&2; done
echo "residual 0.125" >&2
""",
    )
    def draw(seed):
        return filter_paths(files, ranking=ranking, dont_stop=True, script=script, seed=seed)

    assert draw(0) == draw(0)
    assert len({draw(i).steps[1].remaining for i in range(10)}) == 3


def test_path_with_space(tmp_path: Path):
    folder = tmp_path / "dir"
    folder.mkdir()
    (folder / "a b").write_text("a")
    (folder / "c").write_text("c")
    script = _script(
        tmp_path,
        """#!/bin/sh
if [ "$1" = "--verbose" ]; then shift; fi
echo 0.4
for f in "$@"; do echo "dpi 0.2 rni 0.2 $f" >&2; done
echo "residual 0.125" >&2
""",
    )
    result = filter_dir(folder, ranking="dpi", script=script)
    assert result.stop_count == 2
    assert all(path.exists() for path in result.steps[0].remaining)


def test_cli_prints_kept(tmp_path: Path, monkeypatch, capsys):
    folder = tmp_path / "data"
    folder.mkdir()
    for name in ("a", "b"):
        (folder / name).write_text(name)
    script = _script(
        tmp_path,
        """#!/bin/sh
if [ "$1" = "--verbose" ]; then shift; fi
echo 0.5
for f in "$@"; do echo "dpi 0.2 rni 0.2 $f" >&2; done
echo "residual 0.125" >&2
""",
    )
    monkeypatch.setattr("panhard_filter.filter._VENDORED", script)
    with pytest.raises(SystemExit, match="2"):
        main([str(folder)])
    assert main(["--ranking", "dpi", str(folder)]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2


def test_real_script_on_three_dataset_files(tmp_path: Path):
    xz = subprocess.run(["xz", "--version"], capture_output=True)
    bc = subprocess.run(["bc", "--version"], capture_output=True)
    if xz.returncode != 0 or bc.returncode != 0:
        return
    names = [
        "add_two_numbers_01.java",
        "add_two_numbers_02.java",
        "add_two_numbers_03.java",
    ]
    for name in names:
        (tmp_path / name).write_bytes((DATASET / name).read_bytes())
    result = filter_dir(tmp_path, ranking="rni", dont_stop=True, script=REAL)
    assert [step.remaining_count for step in result.steps] == [3, 2]
    assert result.stop_count in (2, 3)
    assert len(result.kept) == result.stop_count
    assert list(tmp_path.iterdir())  # sources stay

@pytest.mark.parametrize(("ranking", "removed"), [("dpi", "a"), ("rni", "c")])
def test_uses_selected_ranking_and_returns_residual(tmp_path, ranking, removed):
    paths = [tmp_path / name for name in ("a", "b", "c")]
    script = _script(
        tmp_path,
        """#!/bin/sh
shift
echo 0.5
for f in "$@"; do
    case "${f##*/}" in
        a) echo "dpi 0.1 rni 0.3 $f" >&2 ;;
        b) echo "dpi 0.2 rni 0.2 $f" >&2 ;;
        c) echo "dpi 0.3 rni 0.1 $f" >&2 ;;
    esac
done
echo "residual 0.125" >&2
""",
    )
    result = filter_paths(paths, ranking=ranking, script=script)
    assert set(paths) - set(result.steps[1].remaining) == {tmp_path / removed}
    assert result.steps[0].residual == 0.125
