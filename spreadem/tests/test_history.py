from http.client import IncompleteRead

import pytest

from urllib.parse import parse_qs, urlsplit

from spreadem.history import GitHubHistory, estimates_for, github_estimates


def step(key, seconds, **fields):
    return dict(dict(name=f"Measure {key}", status="completed", conclusion="success",
                     started_at="2026-12-01T00:00:00Z",
                     completed_at=f"2026-12-01T00:{seconds//60:02}:{seconds%60:02}Z"), **fields)


def run(number):
    return dict(id=number, run_number=number, head_branch="feature/a", status="completed")


def source(fetch):
    return GitHubHistory("owner/repo", "experiments.yml", "feature/a", 50, fetch)


def test_recent_successful_steps():
    seen = []

    def fetch(path):
        if "workflows/" in path:
            assert parse_qs(urlsplit(path).query)["branch"] == ["feature/a"]
            return {"workflow_runs": [run(51), run(50), dict(run(49), head_branch="other"),
                                      *(run(i) for i in range(48, 42, -1))]}
        n = int(path.split("/runs/")[1].split("/")[0])
        seen.append(n)
        assert "/attempts/1/jobs?" in path
        return {"jobs": [dict(conclusion="failure", steps=[
            step("x", [1, 2, 3, 4, 100, 101][48-n]), step("y", 10),
            step("z", 10, conclusion="failure"), step("z", 10, status="skipped"),
            step("z", 1, completed_at=None), step("z", 2, name="Run monitor=()"),
        ]), dict(steps=[step("y", 20)])]}

    assert estimates_for({"x", "y", "z"}, source(fetch)) == {"x": 3, "y": 15}
    assert seen == [48, 47, 46, 45, 44, 43]


def test_pages_and_cutoff():
    jobs = []

    def fetch(path):
        if "workflows/" in path:
            return {"workflow_runs": [run(n) for n in range(49, 20, -1)]}
        jobs.append(path)
        if "page=2" in path:
            return {"jobs": [dict(steps=[step("a", 12)])]}
        return {"jobs": [{}] * 100}

    assert estimates_for({"a", "missing"}, source(fetch)) == {"a": 12}
    assert len(jobs) == 40
    jobs.clear()
    assert estimates_for({"a"}, source(fetch)) == {"a": 12}
    assert len(jobs) == 10


@pytest.mark.parametrize("failure", [OSError("secret"), IncompleteRead(b"secret")])
def test_partial_failure_and_offline(capsys, failure):
    def fetch(path):
        if "workflows/" in path:
            return {"workflow_runs": [run(49), run(48)]}
        if "/49/" in path:
            return {"jobs": [dict(steps=[step("a", 5)])]}
        if "page=2" in path:
            raise failure
        return {"jobs": [dict(steps=[step("a", 20)])] * 100}

    assert estimates_for({"a"}, source(fetch)) == {"a": 5}
    assert github_estimates({"x"}, {}) == {}
    err = capsys.readouterr().err
    assert "warning" in err and "secret" not in err
