import os
import subprocess

import pytest

from experiment_runner import instrumented_analyzers as analyzers
from experiment_runner import mutation_build


def test_checkout_pinned_revision(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.org")
    git("commit", "--allow-empty", "-m", "first")
    revision = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-m", "second")
    dest = tmp_path / "checkout"
    analyzers._checkout(str(repo), revision, dest, os.environ.copy())
    assert git("-C", str(dest), "rev-parse", "HEAD") == revision

    # Simulate receiving a different commit than requested.
    with pytest.raises(RuntimeError, match="revision"):
        analyzers._checkout(str(repo), "HEAD", tmp_path / "wrong", os.environ.copy())


def test_verilator_revision_is_shared():
    assert mutation_build.REVISION == analyzers.VERILATOR_REVISION


@pytest.mark.parametrize("changed", ["IVERILOG_REVISION", "VERILATOR_REVISION"])
def test_analyzer_cache(tmp_path, monkeypatch, changed):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(analyzers, "_require_llvm", lambda: None)
    checkouts = []
    builds = []

    def checkout(url, revision, dest, env):
        checkouts.append((dest.name, revision))

    def install(prefix):
        for name in ("bin/iverilog", "bin/verilator", "lib/ivl/ivl", "lib/ivl/ivlpp",
                     "bin/verilator_bin"):
            path = prefix / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def build(src, prefix, env, bootstrap):
        builds.append(src.name)
        install(prefix)
        if len(builds) == 2:
            raise RuntimeError("interrupted")

    monkeypatch.setattr(analyzers, "_checkout", checkout)
    monkeypatch.setattr(analyzers, "_build_tree", build)
    install(tmp_path / "output/analyzer-prefix")
    with pytest.raises(RuntimeError, match="interrupted"):
        analyzers.ensure_analyzers()
    assert checkouts == [("iverilog", analyzers.IVERILOG_REVISION),
                         ("verilator", analyzers.VERILATOR_REVISION)]
    drivers = analyzers.ensure_analyzers()
    assert len(builds) == 4
    assert analyzers.ensure_analyzers() == drivers
    assert len(builds) == 4

    drivers[1].with_name("verilator_bin").unlink()
    assert analyzers.ensure_analyzers() == drivers
    assert len(builds) == 6
    monkeypatch.setattr(analyzers, changed, "a" * 40)
    assert analyzers.ensure_analyzers() != drivers
    assert len(builds) == 8
