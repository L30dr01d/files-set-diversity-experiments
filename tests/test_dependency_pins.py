import re
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = [ROOT / "pyproject.toml", ROOT / "spreadem/pyproject.toml",
             *sorted(ROOT.glob("tools/*/pyproject.toml"))]
PROJECTS = [tomllib.loads(path.read_text()) for path in MANIFESTS]
LOCAL = {data["project"]["name"] for data in PROJECTS}
SOURCES = PROJECTS[0]["tool"]["uv"]["sources"]


@pytest.mark.parametrize("data", PROJECTS, ids=lambda data: data["project"]["name"])
def test_external_requirements_are_pinned(data):
    build = data["build-system"]["requires"]
    assert build == ["setuptools==84.2.1", "wheel==0.48.0"]
    project = data["project"]
    groups = project.get("optional-dependencies", {}).values()
    for group in [project.get("dependencies", []), *groups]:
        for raw in group:
            req = Requirement(raw)
            if req.name in LOCAL:
                continue
            source = SOURCES.get(req.name, {})
            if req.url:
                assert re.search(r"@[0-9a-f]{40}$", req.url), raw
            elif "git" in source:
                assert re.fullmatch(r"[0-9a-f]{40}", source.get("rev", "")), raw
            else:
                assert re.fullmatch(r"==[\w.+-]+", str(req.specifier)), raw


@pytest.mark.parametrize("python,numpy,scipy", [
    ("3.11", "2.4.6", "1.17.1"),
    ("3.12", "2.5.2", "1.18.0"),
    ("3.14", "2.5.2", "1.18.0"),
])
def test_scientific_package_markers(python, numpy, scipy):
    for data in PROJECTS:
        deps = list(map(Requirement, data["project"].get("dependencies", [])))
        for name, version in (("numpy", numpy), ("scipy", scipy)):
            matches = [dep for dep in deps if dep.name == name]
            if matches:
                active = [str(dep.specifier) for dep in matches
                          if not dep.marker or dep.marker.evaluate({"python_version": python})]
                assert active == [f"=={version}"]


def test_runner_and_gallery_dependencies_are_direct():
    names = {Requirement(raw).name for raw in PROJECTS[0]["project"]["dependencies"]}
    assert {"numpy", "choreographer"} <= names
