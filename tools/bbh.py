"""Download BBH, cache OpenRouter completions, and grade them offline."""

import argparse
import hashlib
import io
import json
import os
import re
import socket
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

REV = "9ee07bd481feebf959a6b59d61ea57bdcf30964d"
SOURCE = f"https://codeload.github.com/suzgunmirac/BIG-Bench-Hard/zip/{REV}"
SHA256 = "f5c7b0b58c65b9a28fa04b36c301e2db0c6997d7ba90cb89f4569680cd0fe530"
API = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "output" / "bbh"


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def dataset(root):
    archive = root / "bbh.zip"
    if not archive.exists():
        raise ValueError("Run download first")
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("BBH archive checksum mismatch")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {
            Path(name).stem: json.loads(z.read(name))["examples"]
            for name in sorted(z.namelist())
            if "/bbh/" in name and name.endswith(".json")
        }


# These upstream examples split comma-containing names across options.
FULL_NAMES = {("movie_recommendation", 163), ("ruin_names", 99), ("ruin_names", 144)}


def payload(task, index, question):
    hints = {
        "navigate": "Answer Yes or No.",
        "causal_judgement": "Answer Yes or No.",
        "sports_understanding": "Answer Yes or No.",
        "web_of_lies": "Answer Yes or No.",
        "boolean_expressions": "Answer True or False.",
        "formal_fallacies": "Answer valid or invalid.",
        "word_sorting": "Separate the words with spaces.",
        "multistep_arithmetic_two": "Give an integer.",
        "object_counting": "Give an integer.",
    }
    hint = hints.get(task, "Use the option letter in parentheses.")
    if (task, index) in FULL_NAMES:
        hint = "Some names are split across options. Give the complete name, including commas."
    if task == "dyck_languages":
        prompt = (
            f'{question}\n\nProvide the final answer in the format "The answer is ANSWER." '
            "Replace ANSWER with the missing closing brackets, separated by spaces. "
            "Do not surround the answer with additional brackets."
        )
    else:
        prompt = f'{question}\n\n{hint} Provide the final answer in the format "The answer is [answer]."'
    return {
        "model": "openai/gpt-4o-mini",
        "temperature": 1.0,
        "max_tokens": 1024,
        "messages": [{"role": "user", "content": prompt}],
    }


RETRYABLE_HTTP = {408, 429, 500, 502, 503, 504}
MAX_RETRIES = 3


class InvalidCompletion(ValueError):
    """An incomplete or malformed API response that can be requested again."""


def request_completion(body, key):
    request = Request(API, data=json.dumps(body).encode(), headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json",
    })
    with urlopen(request, timeout=120) as response:
        result = json.load(response)
    if not isinstance(result, dict):
        raise InvalidCompletion("Invalid OpenRouter response")
    choices = result.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else None
    if not isinstance(choice, dict):
        choice = {}
    error = result.get("error") or choice.get("error")
    if error or choice.get("finish_reason") == "error":
        code = error.get("code") if isinstance(error, dict) else None
        reason = f"OpenRouter generation failed (code={code}, id={result.get('id')})"
        if error and code not in RETRYABLE_HTTP:
            raise ValueError(reason)
        raise InvalidCompletion(reason)
    message = choice.get("message")
    if not isinstance(message, dict) or (
        not isinstance(message.get("content"), str) and not message.get("refusal")
    ):
        raise InvalidCompletion("Missing completion content")
    return result


def complete(body, key, trial="completion"):
    for attempt in range(MAX_RETRIES + 1):
        try:
            return request_completion(body, key)
        except (URLError, ConnectionError, TimeoutError, socket.timeout, HTTPException,
                json.JSONDecodeError, UnicodeDecodeError, InvalidCompletion) as exc:
            delay = 2 ** (attempt + 1)
            if isinstance(exc, HTTPError):
                if exc.code not in RETRYABLE_HTTP:
                    raise
                retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
                if retry_after.isdigit():
                    delay = int(retry_after)
                exc.close()
            if attempt == MAX_RETRIES:
                raise ValueError(f"{trial} failed after {attempt + 1} attempts: {exc}") from exc
            print(f"{trial}: {exc}. Retry {attempt + 1}/{MAX_RETRIES} in {delay}s",
                  file=sys.stderr, flush=True)
            time.sleep(delay)


def slots(root, tasks, repeats):
    for task, examples in tasks.items():
        directory = root / "raw" / task
        if task == "dyck_languages":
            directory /= "v2"
        for index, example in enumerate(examples):
            body = payload(task, index, example["input"])
            for trial in range(1, repeats + 1):
                path = directory / f"{index:04d}-{trial}.json"
                record = dict(revision=REV, task=task, index=index, trial=trial, request=body)
                if path.exists():
                    cached = json.loads(path.read_bytes())
                    if any(cached[k] != v for k, v in record.items()):
                        raise ValueError(f"Incompatible cache at {path}. Use another --root")
                    record = cached
                yield path, record, example["target"]


def collect(args, tasks):
    pending = [(p, r) for p, r, _ in slots(args.root, tasks, args.repeats)
               if "response" not in r]
    jobs = pending[:args.limit]
    print(f"{len(pending)} missing completions, {len(jobs)} selected", flush=True)
    if args.dry_run or not jobs:
        return
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise ValueError("Set OPENROUTER_API_KEY to collect outputs")

    def run(job):
        path, record = job
        record["response"] = complete(record["request"], key, path.relative_to(args.root))
        record["saved_at"] = datetime.now(timezone.utc).isoformat()
        save(path, json.dumps(record, ensure_ascii=False).encode())

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for start in range(0, len(jobs), args.workers):
            batch = jobs[start:start + args.workers]
            list(pool.map(run, batch))
            print(f"Saved {start + len(batch)}/{len(jobs)}", flush=True)


def extract_answer(text):
    # Take the last declaration even if an earlier one matched the target.
    parts = re.split(r"\bthe\s+(?:final\s+)?answer\s+is\b\s*:?\s*", text, flags=re.I)
    if len(parts) == 1:
        return None
    answer = parts[-1].strip().removesuffix(".").strip()
    if not answer or "\n" in answer:
        return None

    # Quotes may enclose the entire declaration or just its value.
    for left, right in [('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’"), ("`", "`"), ("**", "**")]:
        if not answer.endswith(right):
            continue
        if answer.startswith(left):
            answer = answer[len(left):-len(right)]
        elif parts[-2].rstrip().endswith(left):
            answer = answer[:-len(right)]
        else:
            continue
        answer = answer.strip().removesuffix(".").strip()
        break
    return answer or None


def grade(task, expected, choice):
    answer = extract_answer(choice["message"].get("content") or "")
    status = "graded"
    if choice.get("finish_reason") == "length":
        status = "truncated"
    elif choice["message"].get("refusal") or choice.get("finish_reason") == "content_filter":
        status = "refusal"
    elif not answer:
        status = "format_error"

    def normalize(value):
        value = " ".join(value.casefold().split())
        if task == "dyck_languages":
            return value.replace(" ", "")
        if re.fullmatch(r"\([A-Z]\)", expected):
            if re.fullmatch("[a-z]", value):
                return f"({value})"
            # Allow trailing option text, but reject multiple option markers.
            option = re.match(r"\([a-z]\)(?=$|\s|[.:-])", value)
            if option and not re.search(r"\([a-z]\)", value[option.end():]):
                return option.group()
        return value

    correct = status == "graded" and normalize(answer) == normalize(expected)
    return dict(answer=answer, status=status, correct=correct)


def label(args, tasks):
    rows = {}
    for path, record, target in slots(args.root, tasks, args.repeats):
        task, index = record["task"], record["index"]
        row = rows.setdefault((task, index), dict(task=task, index=index, expected=target,
                                                 trials=[], repeats=args.repeats))
        if "response" in record:
            result = grade(task, target, record["response"]["choices"][0])
            row["trials"].append(dict(trial=record["trial"], raw=str(path.relative_to(args.root)),
                                      **result))
    finished = failures = 0
    for row in rows.values():
        ratio = None
        if len(row["trials"]) == args.repeats:
            ratio = sum(t["correct"] for t in row["trials"]) / args.repeats
            finished += 1
            failures += ratio < 0.5
        row.update(correctness_ratio=ratio, failed=None if ratio is None else ratio < 0.5)
    suffix = f"-{next(iter(tasks))}" if args.tasks else ""
    output = args.root / f"labels-{args.repeats}{suffix}.jsonl"
    save(output, "".join(json.dumps(row) + "\n" for row in rows.values()).encode())
    trials = [trial for row in rows.values() for trial in row["trials"]]
    correct = sum(t["correct"] for t in trials)
    rate = f"{failures / finished:.2%}" if finished else "n/a"
    accuracy = f"{correct / len(trials):.2%}" if trials else "n/a"
    print(f"Wrote {output}")
    print(f"Inputs: {finished}/{len(rows)} complete, {finished - failures} passed, "
          f"{failures} failed ({rate} of complete inputs)")
    print(f"Responses: {correct}/{len(trials)} correct ({accuracy}), "
          f"{sum(t['status'] == 'format_error' for t in trials)} format errors")


def positive(value):
    if int(value) < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return int(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("download")
    run = commands.add_parser("collect")
    for command in (run, commands.add_parser("label")):
        command.add_argument("--repeats", type=positive, default=3)
        command.add_argument("--tasks", nargs="+", help="select one or more BBH tasks")
    run.add_argument("--workers", type=positive, default=4)
    run.add_argument("--limit", type=positive, help="maximum new completions this run")
    run.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.action == "download" and not (args.root / "bbh.zip").exists():
        with urlopen(SOURCE, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise ValueError("BBH download checksum mismatch")
        save(args.root / "bbh.zip", data)
    tasks = dataset(args.root)
    if args.action == "download":
        for name, examples in tasks.items():
            print(name, len(examples))
        return
    if args.tasks:
        unknown = set(args.tasks) - tasks.keys()
        if unknown:
            parser.error(f"Unknown tasks: {sorted(unknown)}")
        tasks = {name: tasks[name] for name in args.tasks}
    elif args.action == "collect" or not (args.root / "raw/web_of_lies").exists():
        del tasks["web_of_lies"]
    if args.action == "collect":
        collect(args, tasks)
    elif args.tasks:
        for name, examples in tasks.items():
            label(args, {name: examples})
    else:
        label(args, tasks)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        raise SystemExit(str(error))
