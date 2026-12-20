import hashlib
import json
import stat
from zipfile import ZipFile, ZipInfo

import pytest

from experiment_runner.t5 import corpus
from experiment_runner.t5.corpus import split, validate_members


def test_split_and_zip(tmp_path, monkeypatch):
    paths = [f"file{i}.txt" for i in range(4457)]
    m = split(paths, 0)
    assert list(map(len, (m['queries'], m['references'], m['unused']))) == [450,4000,7]
    assert split(paths[::-1], 0) == m != split(paths, 1)
    assert sorted(sum(m.values(), [])) == sorted(paths)
    with pytest.raises(ValueError):
        validate_members(['a/./b.txt','a/b.txt'])

    archive = tmp_path / "source.zip"
    with ZipFile(archive, "w") as fixture:
        fixture.mkdir("t5/")
        fixture.writestr("t5/.DS_Store", b"archive metadata")
        fixture.writestr("t5/first.TEXT", b"identical")
        fixture.writestr("t5/second.txt", b"identical")
    monkeypatch.setattr(corpus, "SUFFIX_COUNTS", {".txt": 2})
    monkeypatch.setattr(corpus, "ZIP_SHA1", hashlib.sha1(archive.read_bytes()).hexdigest())

    names = corpus.extract_verified_zip(archive, tmp_path / "extracted")
    assert names == ["t5/first.TEXT", "t5/second.txt"]
    assert corpus.label(names[0]) == "txt"
    assert not (tmp_path / "extracted" / "t5" / ".DS_Store").exists()
    for name in names:
        assert (tmp_path / "extracted" / name).read_bytes() == b"identical"

    work = tmp_path / "work"
    manifests = corpus.prepare(str(archive), work)
    assert manifests == work / "manifests"
    assert (work / "t5.zip").read_bytes() == archive.read_bytes()
    assert sorted(path.name for path in manifests.iterdir()) == [
        f"{seed}.json" for seed in range(10)
    ]
    path = manifests / "0.json"
    frozen = corpus.read_manifest(path, names, 0)
    expected = hashlib.sha256(
        b'{"queries":["t5/first.TEXT","t5/second.txt"],"references":[],"unused":[]}'
    ).hexdigest()
    assert frozen["digest"] == expected
    frozen["queries"].reverse()
    path.write_text(json.dumps(frozen), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest"):
        corpus.read_manifest(path, names, 0)

    # A cache hit restores the ZIP directly into the preparation directory.
    cached = work / "t5.zip"
    corpus.prepare(str(cached), work)
    assert corpus.read_manifest(path, names, 0)["digest"] == expected
    cached.write_bytes(b"corrupt cache entry")
    with pytest.raises(ValueError, match="SHA-1 mismatch"):
        corpus.prepare(str(cached), work)


@pytest.mark.parametrize(
    ("names", "match"),
    [
        (["../outside.txt"], "path"),
        (["/absolute.txt"], "path"),
        (["a\\b.txt"], "path"),
        (["C:/drive.txt"], "path"),
        (["same.txt", "same.txt"], "collision"),
        (["same.txt", "SAME.txt"], "collision"),
        (["a.txt", "a.txt/child.txt"], "collision"),
        (["only.txt"], "counts"),
        (["one.txt", "two.txt", "elsewhere/.DS_Store"], "counts"),
        (["one.txt", "two.txt", "t5/.ds_store"], "counts"),
        (["one.txt", "two.txt", "t5/other.bin"], "counts"),
        (["t5/.DS_Store", "t5/.DS_Store"], "collision"),
        (["t5/.DS_Store"], "regular"),
        (["symlink.txt"], "regular"),
        (["symlink.txt/"], "regular"),
        (["../"], "path"),
        (["same.txt/", "same.txt"], "collision"),
        (["same.txt/", "same.txt/"], "collision"),
    ],
)
def test_invalid_members_leave_no_extraction(tmp_path, monkeypatch, names, match):
    archive = tmp_path / "fixture.zip"
    with ZipFile(archive, "w") as fixture:
        if len(names) == 2 and names[0] == names[1]:
            fixture.writestr(names[0], b"a")
            with pytest.warns(UserWarning, match="Duplicate name"):
                fixture.writestr(names[1], b"b")
        elif names[0].startswith("symlink.txt") or names == ["t5/.DS_Store"]:
            member = ZipInfo(names[0])
            member.create_system = 3
            member.external_attr = (stat.S_IFLNK | 0o777) << 16
            fixture.writestr(member, b"target")
        else:
            for name in names:
                if name.endswith("/"):
                    fixture.mkdir(name)
                else:
                    fixture.writestr(name, b"sample")
    monkeypatch.setattr(corpus, "SUFFIX_COUNTS", {".txt": 2})
    monkeypatch.setattr(corpus, "ZIP_SHA1", hashlib.sha1(archive.read_bytes()).hexdigest())

    root = tmp_path / "extracted"
    with pytest.raises(ValueError, match=match):
        corpus.extract_verified_zip(archive, root)
    assert not root.exists()


def test_bad_digest(tmp_path):
    archive = tmp_path / "fixture.zip"
    with ZipFile(archive, "w") as fixture:
        fixture.writestr("fake.txt", b"wrong corpus")
    work = tmp_path / "work"
    with pytest.raises(ValueError, match="SHA-1"):
        corpus.prepare(str(archive), work)
    assert not (work / "t5.zip").exists()
    assert not (work / "manifests").exists()


def test_html_response(tmp_path, monkeypatch):
    from io import BytesIO

    response = BytesIO(b"<html>not an archive</html>")
    response.headers = {"Content-Type": "text/html; charset=UTF-8"}
    response.geturl = lambda: "https://example.invalid/t5.zip"
    monkeypatch.setattr(corpus, "urlopen", lambda *args, **kwargs: response)
    work = tmp_path / "work"
    with pytest.raises(ValueError, match="HTML"):
        corpus.prepare("https://example.invalid/t5.zip", work)
    assert not (work / "t5.zip").exists()


def test_https_redirect_rejects_plaintext_before_following():
    from urllib.request import Request

    request = Request("https://example.invalid/t5.zip")
    handler = corpus._HTTPSRedirectHandler()
    with pytest.raises(ValueError, match="non-HTTPS"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://example.invalid/t5.zip")
    redirect = handler.redirect_request(
        request, None, 302, "Found", {}, "https://mirror.invalid/t5.zip"
    )
    assert redirect.full_url == "https://mirror.invalid/t5.zip"
