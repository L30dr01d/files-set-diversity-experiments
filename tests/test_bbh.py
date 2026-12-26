import importlib.util
import io
import json
from pathlib import Path
from urllib.error import HTTPError

import pytest

spec = importlib.util.spec_from_file_location("bbh", Path(__file__).parents[1] / "tools/bbh.py")
bbh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bbh)


def choice(text, reason="stop"):
    return {"message": {"content": text}, "finish_reason": reason}


def test_dyck_prompt_uses_separate_cache(tmp_path):
    old = tmp_path / "raw/dyck_languages/0000-1.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"response": {}}')
    tasks = {"dyck_languages": [{"input": "[ [", "target": "] ]"}]}
    path, record, _ = next(bbh.slots(tmp_path, tasks, 1))
    assert path == old.parent / "v2" / old.name
    assert "response" not in record
    prompt = record["request"]["messages"][0]["content"]
    assert "The answer is ANSWER." in prompt
    assert "[answer]" not in prompt


@pytest.mark.parametrize("task,target,answer,correct", [
    ("navigate", "Yes", "yes", True),
    ("object_counting", "2", "12", False),
    ("formal_fallacies", "valid", "invalid", False),
    ("date_understanding", "(A)", "a", True),
    ("movie_recommendation", "(C)", "(C) Forrest Gump", True),
    ("movie_recommendation", "(C)", "(c) - Forrest Gump", True),
    ("movie_recommendation", "(C)", "(C). Forrest Gump", True),
    ("movie_recommendation", "(C)", "(A) Orlando", False),
    ("movie_recommendation", "(C)", "Forrest Gump", False),
    ("movie_recommendation", "(C)", "(C) or (D)", False),
    ("movie_recommendation", "(C)", "(C) and (d)", False),
    ("navigate", "Yes", "Yes with explanation", False),
    ("dyck_languages", "] } >", "]}>", True),
    ("word_sorting", "one two", "two one", False),
])
def test_grade(task, target, answer, correct):
    result = bbh.grade(task, target, choice(f"Reasoning.\nThe answer is {answer}."))
    assert result["correct"] is correct


@pytest.mark.parametrize("text", [
    "The final answer is: The answer is False.",
    'So, the final answer is "The answer is False."',
    'The answer is "False".',
    "Therefore, “The answer is False.”",
    "So, the final answer is: **The answer is False.**",
    "The answer is `False`.",
    "The answer is True. Actually, the answer is False.",
    "The answer is True.\n\nThe answer is False.",
])
def test_final_answer_variants(text):
    assert bbh.grade("boolean_expressions", "False", choice(text)) == {
        "answer": "False", "correct": True, "status": "graded",
    }


@pytest.mark.parametrize("text", [
    "The answer is False. Correction: The answer is True.",
    "The answer is False.\nActually, True.",
    "The answer is False or True.",
    "The answer is False.\nThe answer is",
])
def test_no_partial_or_earlier_match(text):
    assert not bbh.grade("boolean_expressions", "False", choice(text))["correct"]


def test_format_and_truncation():
    assert bbh.grade("navigate", "Yes", choice("Yes"))["status"] == "format_error"
    result = bbh.grade("navigate", "Yes", choice("The answer is Yes.", "length"))
    assert result == {"answer": "Yes", "correct": False, "status": "truncated"}


def test_collection_resume_and_relabel(tmp_path, monkeypatch):
    tasks = {"navigate": [{"input": "Return?", "target": "Yes"}], "web_of_lies": []}
    monkeypatch.setattr(bbh, "dataset", lambda root: tasks.copy())
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy-secret")
    responses = iter(["Yes", "No", "No"])

    def fake_request(request, timeout):
        assert request.full_url == bbh.API
        assert request.get_header("Authorization") == "Bearer dummy-secret"
        body = json.loads(request.data)
        assert body["model"] == "openai/gpt-4o-mini"
        assert body["messages"][0]["content"].startswith("Return?")
        result = {"choices": [choice(f"The answer is {next(responses)}.")], "usage": {"cost": 1}}
        return io.BytesIO(json.dumps(result).encode())

    monkeypatch.setattr(bbh, "urlopen", fake_request)
    args = ["--root", str(tmp_path)]
    collect = args + ["collect", "--workers", "1"]
    labels = tmp_path / "labels-3.jsonl"
    bbh.main(collect + ["--dry-run"])
    bbh.main(collect + ["--limit", "1"])
    bbh.main(args + ["label"])
    assert json.loads(labels.read_text())["failed"] is None
    bbh.main(collect)
    monkeypatch.delenv("OPENROUTER_API_KEY")
    bbh.main(collect)
    bbh.main(args + ["label"])
    row = json.loads(labels.read_text())
    assert row["failed"] and row["correctness_ratio"] == 1 / 3
    raw = (tmp_path / row["trials"][0]["raw"]).read_text()
    assert "dummy-secret" not in raw
    assert json.loads(raw)["response"]["usage"]["cost"] == 1
    tasks["navigate"][0]["input"] = "Changed"
    with pytest.raises(ValueError, match="Incompatible cache"):
        bbh.main(collect)


def test_task_labels_preserve_combined_file(tmp_path, monkeypatch, capsys):
    tasks = {name: [{"input": "Q", "target": "Yes"}] for name in ("navigate", "other")}
    monkeypatch.setattr(bbh, "dataset", lambda root: tasks)
    combined = tmp_path / "labels-3.jsonl"
    combined.write_text("original")
    path, record, _ = next(bbh.slots(tmp_path, tasks, 3))
    record["response"] = {"choices": [choice("The answer is Yes.")]}
    bbh.save(path, json.dumps(record).encode())
    bbh.main(["--root", str(tmp_path), "label", "--tasks", "navigate"])
    result = json.loads((tmp_path / "labels-3-navigate.jsonl").read_text())
    assert result["task"] == "navigate" and result["failed"] is None
    assert combined.read_text() == "original"
    output = capsys.readouterr().out
    assert "0/1 complete" in output and "1/1 correct" in output


def test_rate_limit_then_api_error(monkeypatch):
    replies = iter([HTTPError(bbh.API, 429, "busy", {"Retry-After": "0"}, None),
                    io.BytesIO(b'{"error":{"message":"bad"}}')])

    def request(*args, **kwargs):
        result = next(replies)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(bbh, "urlopen", request)
    with pytest.raises(ValueError, match="generation failed"):
        bbh.complete({}, "key")


def test_restart_completion_after_network_and_read_failures(monkeypatch):
    from http.client import IncompleteRead
    from urllib.error import URLError

    class BrokenStream(io.BytesIO):
        def read(self, *args):
            raise IncompleteRead(b'{"choices":')

    broken = BrokenStream()
    success = {"choices": [choice("The answer is Yes.")]}
    replies = iter([URLError(ConnectionResetError(54, "Connection reset by peer")),
                    broken, io.BytesIO(b'{"choices":'), io.BytesIO(json.dumps(success).encode())])
    requests = []
    delays = []

    def request(req, timeout):
        requests.append(req)
        result = next(replies)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(bbh, "urlopen", request)
    monkeypatch.setattr(bbh.time, "sleep", delays.append)
    assert bbh.complete({"model": "test"}, "key") == success
    assert broken.closed
    assert len({id(req) for req in requests}) == 4
    assert all(json.loads(req.data) == {"model": "test"} for req in requests)
    assert delays == [2, 4, 8]


def test_retry_exhaustion_leaves_trial_missing(tmp_path, monkeypatch):
    tasks = {"navigate": [{"input": "Q", "target": "Yes"}]}
    monkeypatch.setattr(bbh, "dataset", lambda root: tasks)
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")
    delays = []
    monkeypatch.setattr(bbh.time, "sleep", delays.append)

    def disconnect(*args, **kwargs):
        raise ConnectionResetError("reset")

    monkeypatch.setattr(bbh, "urlopen", disconnect)
    with pytest.raises((ConnectionResetError, ValueError), match="reset"):
        bbh.main(["--root", str(tmp_path), "collect", "--tasks", "navigate", "--limit", "1"])
    assert delays == [2, 4, 8]
    assert not (tmp_path / "raw").exists()


def test_no_retry_on_auth_failure(monkeypatch):
    def unauthorized(*args, **kwargs):
        raise HTTPError(bbh.API, 401, "unauthorized", {}, None)

    monkeypatch.setattr(bbh, "urlopen", unauthorized)
    monkeypatch.setattr(bbh.time, "sleep", lambda delay: pytest.fail("unexpected retry"))
    with pytest.raises(HTTPError):
        bbh.complete({}, "key")
