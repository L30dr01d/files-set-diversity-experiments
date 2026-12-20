import json
import math
import random
from hashlib import sha256

import pytest

from experiment_runner.config import Experiment, T5_TYPE
from experiment_runner.measurements import Measurement
from experiment_runner.results import write_cell
from experiment_runner.t5 import corpus
from experiment_runner.t5.report import collect, paired_p, summarize
from experiment_runner.t5.trial import METHODS

EXP = Experiment("35_t5_classification", T5_TYPE, "t5", ("t5",), METHODS)
PATHS = [
    f"sample-{index}{'.TEXT' if suffix == '.txt' and index == 0 else suffix}"
    for suffix, count in corpus.SUFFIX_COUNTS.items()
    for index in range(count)
]


def payload(method, seed, paths=PATHS, *, correct=None):
    manifest = corpus.manifest(paths, seed)
    digest = manifest.pop("digest")
    references = {
        label: next(i for i, name in enumerate(manifest["references"]) if corpus.label(name) == label)
        for label in (suffix[1:] for suffix in corpus.SUFFIX_COUNTS)
    }
    if correct is None:
        correct = 225 if method == "lzjd" else 226
    predictions = []
    for query, name in enumerate(manifest["queries"]):
        truth = corpus.label(name)
        prediction = truth if query < correct else ("html" if truth == "txt" else "txt")
        predictions.append(dict(query=query, reference=references[prediction],
                                distance=0.5, truth=truth, prediction=prediction))
    versions = {"python": "3.14.2"}
    if method == "levassor":
        versions["levassor"] = "0.1.0"
    else:
        versions.update(compiler="g++ 13", encoding="lowercase hex")
    return dict(method=method, seed=seed, revision="a" * 40, corpus_sha1=corpus.ZIP_SHA1,
                manifest=manifest, manifest_sha256=digest, workers=2, cpu_model="fixture CPU",
                versions=versions, preprocessing_s=2, classification_s=1 + 2 * (seed % 2),
                comparisons=1800000, correct=correct, predictions=predictions)


def write(root, data):
    method, seed = data["method"], data["seed"]
    job = Measurement(f"{EXP.id}.{method}.seed-{seed}", ("t5",), (method,), seed)
    write_cell(root, EXP, job, "t5", method, data)


def test_paired_report(tmp_path):
    keys = [(method, seed) for method in METHODS for seed in range(10)]
    for index, key in enumerate(keys):
        write(tmp_path / f"artifact-{index:02}", payload(*key))
    unrelated = tmp_path / "another-experiment"
    unrelated.mkdir()
    (unrelated / "ignored.json").write_text("invalid json")

    cells = collect(EXP, tmp_path)
    assert set(cells) == set(keys)
    report = summarize(cells)
    assert report["lzjd"]["accuracy_pct"] == {"mean": 50, "sd": 0}
    assert report["lzjd"]["classification_s"] == {"mean": 2, "sd": math.sqrt(10 / 9)}
    assert report["lzjd"]["preprocessing_s"] == {"mean": 2, "sd": 0}
    assert report["lzjd"]["paired_p"] is None
    assert report["levassor"]["paired_p"] == 2 / 1024
    random.Random(12).shuffle(keys)
    assert report == summarize({key: cells[key] for key in keys})

    next((tmp_path / "artifact-00").rglob("*.json")).unlink()
    partial = collect(EXP, tmp_path)
    assert len(partial) == 39
    with pytest.raises(ValueError):
        summarize(partial)
    write(tmp_path / "duplicate", next(iter(partial.values())))
    with pytest.raises(ValueError):
        collect(EXP, tmp_path)


@pytest.mark.parametrize("field,value", [
    ("workers", 3),
    ("revision", "b" * 40),
    ("manifest_sha256", "0" * 64),
    ("correct", 0),
    ("comparisons", 0),
    ("classification_s", float("inf")),
    ("preprocessing_s", float("nan")),
    ("corpus_sha1", "c" * 40),
    ("versions", {"python": "3.14.1", "compiler": "g++ 13", "encoding": "lowercase hex"}),
    ("truth", "wrong"),
    ("reference", 4000),
    ("query", 1),
    ("distance", -1.0),
    ("measurement", "wrong"),
])
def test_corrupt_cell(tmp_path, field, value):
    write(tmp_path / "first", payload("lzjd", 0))
    write(tmp_path / "second", payload("mlzjd1", 1))
    path = next((tmp_path / "second").rglob("*.json"))
    record = json.loads(path.read_text())
    target = record["payload"]
    if field in target["predictions"][0]:
        target = target["predictions"][0]
    elif field in record:
        target = record
    target[field] = value
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError):
        collect(EXP, tmp_path)


def test_wrong_split_order_with_valid_checksum(tmp_path):
    data = payload("lzjd", 0)
    data["manifest"]["unused"].reverse()
    encoded = json.dumps(data["manifest"], ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode()
    data["manifest_sha256"] = sha256(encoded).hexdigest()
    write(tmp_path, data)
    with pytest.raises(ValueError):
        collect(EXP, tmp_path)


def test_wrong_class_counts_with_valid_checksum(tmp_path):
    write(tmp_path, payload("lzjd", 0, [*PATHS[:-1], "replacement.html"]))
    with pytest.raises(ValueError, match="suffix counts"):
        collect(EXP, tmp_path)


def test_different_sample_universe(tmp_path):
    write(tmp_path / "first", payload("lzjd", 0))
    write(tmp_path / "second", payload("mlzjd1", 1, [*PATHS[:-1], "replacement.gif"]))
    with pytest.raises(ValueError, match="sample universe"):
        collect(EXP, tmp_path)


def test_exact_paired_sign_enumeration():
    assert paired_p([0] * 10) is None
    assert paired_p([1] * 10) == 2 / 1024
    assert paired_p([1, -1, 0]) == 1.0
    assert paired_p([1, 1, -2]) == 1.0
    assert paired_p([1, 1, -1, 2]) == 0.5


def test_html_table(tmp_path, monkeypatch, capsys):
    from dataclasses import replace

    from experiment_runner import cli

    ordinary = replace(EXP, id="ordinary", type="coverage_with_filter_fast")
    monkeypatch.setattr(cli, "load_config", lambda root: [EXP, ordinary])

    def render_plot(exp, results_dir, output_dir):
        assert exp == ordinary
        (output_dir / "ordinary.html").write_text("ordinary plot")

    monkeypatch.setattr(cli, "render", render_plot)
    results, output = tmp_path / "results", tmp_path / "output"
    report = output / f"{EXP.id}.html"
    args = ["aggregate", "--results-dir", str(results), "--output-dir", str(output)]

    for method in METHODS:
        for seed in corpus.SEEDS:
            write(results, payload(method, seed, correct=225 if method == "mlzjd1" else None))
    assert cli.main(args) == 0
    html = report.read_text()
    assert html.count('<th scope="col"') == 5
    assert 'Levassor' in html and 'Preprocessing time' in html
    assert 'Plotly' not in html and 'Queries with ties' not in html
    assert all(row in html for row in ('Classification time', 'Accuracy', 'p-value', 'Preprocessing time'))
    assert all(value in html for value in ("2.00 (1.05)", "50.00 (0.00)", "0.002", "identical", "—"))
    assert (output / "ordinary.html").read_text() == "ordinary plot"

    first = next(path for path in results.rglob("*.json") if "lzjd.seed-0" in path.name)
    first.unlink()
    assert cli.main(args) == 0
    incomplete_html = report.read_text()
    assert '<table' not in incomplete_html
    assert "LZJD, seed 0" in incomplete_html

    for invalid_json in ("invalid json", "[" * 100000 + "]" * 100000):
        first.write_text(invalid_json)
        (output / "ordinary.html").unlink()
        assert cli.main(args) == 0
        assert '<table' not in report.read_text()
        assert "invalid" in report.read_text()
        assert "invalid t5 cell" in capsys.readouterr().err
        assert (output / "ordinary.html").read_text() == "ordinary plot"
