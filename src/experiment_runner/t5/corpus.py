"""Verify the original t5 archive and create ordered split manifests."""

import hashlib
import http.client
import json
import random
import shutil
import stat
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path, PurePosixPath
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
from zipfile import ZipFile

ZIP_SHA1 = "183f68b1626feec47653fda7391cfbf21e0e0ded"
SUFFIX_COUNTS = {
    ".html": 1093,
    ".pdf": 1073,
    ".txt": 711,
    ".doc": 533,
    ".ppt": 368,
    ".jpg": 362,
    ".xls": 250,
    ".gif": 67,
}
SEEDS = range(10)
_COPY_BUFFER = 1024 * 1024


class _HTTPSRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("t5 source redirected to a non-HTTPS URL")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


urlopen = build_opener(_HTTPSRedirectHandler()).open


def label(path: str) -> str:
    """Return the t5 class, including the archive's .text spelling of txt."""
    suffix = PurePosixPath(path).suffix.lower()
    return "txt" if suffix == ".text" else suffix.removeprefix(".")


def validate_suffix_counts(names: list[str]) -> None:
    counts = Counter(f".{label(name)}" for name in names)
    if counts != SUFFIX_COUNTS:
        raise ValueError(f"unexpected t5 suffix counts: {dict(counts)}")


def validate_members(names: list[str]) -> None:
    """Reject unsafe paths and collisions before creating any files."""
    files = set()
    entries = set()
    prefixes = {}
    for name in names:
        is_directory = name.endswith("/")
        parts = name.removesuffix("/").split("/")
        if any(part in {"", ".", ".."} for part in parts) or any(
            forbidden in name for forbidden in ("\\", "\0", ":")
        ):
            raise ValueError(f"unsafe ZIP member path {name!r}")

        key = []
        for index, part in enumerate(parts, start=1):
            key.append(unicodedata.normalize("NFC", part.casefold()))
            normalized = tuple(key)
            original = tuple(parts[:index])
            if prefixes.setdefault(normalized, original) != original:
                raise ValueError(f"ZIP member path collision at {name!r}")
            if normalized in files:
                raise ValueError(f"ZIP member path collision at {name!r}")
        if normalized in entries:
            raise ValueError(f"ZIP member path collision at {name!r}")
        entries.add(normalized)
        if not is_directory:
            files.add(normalized)

    for path in prefixes:
        if path[:-1] in files:
            raise ValueError(f"ZIP member path collision at {'/'.join(prefixes[path])!r}")


def _verify_digest(stream) -> None:
    actual = hashlib.file_digest(stream, "sha1").hexdigest()
    if actual != ZIP_SHA1:
        raise ValueError(f"t5 ZIP SHA-1 mismatch (expected {ZIP_SHA1}, got {actual})")
    stream.seek(0)


def extract_verified_zip(archive: Path, root: Path) -> list[str]:
    """Verify and unpack an archive into a new root, returning its sorted names."""
    with archive.open("rb") as stream:
        _verify_digest(stream)
        with ZipFile(stream) as zip_file:
            members = zip_file.infolist()
            validate_members([member.orig_filename for member in members])
            for member in members:
                mode = stat.S_IFMT(member.external_attr >> 16)
                is_directory = member.orig_filename.endswith("/")
                if is_directory:
                    if mode not in (0, stat.S_IFDIR) or member.file_size or (
                        member.external_attr & 0x08
                    ):
                        raise ValueError(
                            f"ZIP member has irregular directory metadata: {member.orig_filename!r}"
                        )
                else:
                    if mode not in (0, stat.S_IFREG) or (member.external_attr & 0x18):
                        raise ValueError(
                            f"ZIP member must be a regular file: {member.orig_filename!r}"
                        )
                if member.flag_bits & 1:
                    raise ValueError(f"encrypted ZIP member {member.orig_filename!r}")

            # The original archive includes this Finder metadata beside the corpus.
            members = [member for member in members if member.orig_filename != "t5/.DS_Store"]
            names = [
                member.orig_filename for member in members if not member.orig_filename.endswith("/")
            ]
            validate_suffix_counts(names)

            root.mkdir()
            try:
                for member in members:
                    destination = root / member.orig_filename
                    if member.orig_filename.endswith("/"):
                        destination.mkdir(parents=True, exist_ok=True)
                        continue
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with zip_file.open(member) as source, destination.open("xb") as target:
                        shutil.copyfileobj(source, target, _COPY_BUFFER)
            except BaseException:
                shutil.rmtree(root)
                raise
    return sorted(names)


def split(paths: list[str], seed: int) -> dict[str, list[str]]:
    ordered = sorted(paths)
    random.Random(seed).shuffle(ordered)
    return {
        "queries": ordered[:450],
        "references": ordered[450:4450],
        "unused": ordered[4450:],
    }


def _canonical_json(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def manifest(paths: list[str], seed: int) -> dict[str, list[str] | str]:
    """Build the frozen lists and their SHA-256 digest."""
    partition = split(paths, seed)
    return {**partition, "digest": hashlib.sha256(_canonical_json(partition)).hexdigest()}


def read_manifest(path: Path, paths: list[str], seed: int) -> dict[str, list[str] | str]:
    """Verify the saved ordered lists and digest against the extracted corpus."""
    expected = manifest(paths, seed)
    if json.loads(path.read_text(encoding="utf-8")) != expected:
        raise ValueError(f"t5 manifest does not match the extracted corpus for seed {seed}: {path}")
    return expected


def _stage_archive(source: str, destination: Path) -> None:
    if "://" not in source:
        shutil.copyfile(source, destination)
        return
    if urlsplit(source).scheme != "https":
        raise ValueError("t5 source URL must use HTTPS")

    for attempt in range(3):
        try:
            with urlopen(source, timeout=60) as response:
                if urlsplit(response.geturl()).scheme != "https":
                    raise ValueError("t5 source redirected to a non-HTTPS URL")
                content_type = response.headers.get("Content-Type", "").partition(";")[0]
                if content_type.strip().lower() in {"text/html", "application/xhtml+xml"}:
                    raise ValueError("t5 source returned HTML instead of a ZIP")
                with destination.open("wb") as target:
                    shutil.copyfileobj(response, target, _COPY_BUFFER)
            return
        except (URLError, OSError, http.client.HTTPException):
            if attempt == 2:
                raise


def prepare(source: str, work: Path) -> Path:
    """Stage a local or HTTPS archive and publish the verified split manifests."""
    work.mkdir(parents=True, exist_ok=True)
    manifests = work / "manifests"
    with tempfile.TemporaryDirectory(dir=work) as directory:
        staging = Path(directory)
        archive = staging / "t5.zip"
        _stage_archive(source, archive)
        names = extract_verified_zip(archive, staging / "corpus")

        for seed in SEEDS:
            (staging / f"{seed}.json").write_bytes(_canonical_json(manifest(names, seed)))

        manifests.mkdir(exist_ok=True)
        archive.replace(work / "t5.zip")
        for seed in SEEDS:
            name = f"{seed}.json"
            (staging / name).replace(manifests / name)
    return manifests
