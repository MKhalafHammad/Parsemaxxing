"""Package store, in-memory viewer and compare (design 7.15)."""

import hashlib
import io
import os
import stat
import tarfile

import pytest

from parsemaxxing.ta_store import IntegrityError, MissingPackage, PackageStore
from parsemaxxing.ta_store.diff import compare
from parsemaxxing.ta_store.package_view import (
    PackageRefused,
    file_list,
    package_bytes,
    package_files,
    read_file,
)

APP = "TA-parsemaxxing-acme-fw"


def tgz(members: dict[str, bytes], kind: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (kind or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target.decode()
            tar.addfile(info)
    return buf.getvalue()


PROPS = b"[acme:fw]\nSHOULD_LINEMERGE = false\nTIME_FORMAT = %s\n"
PKG = tgz({f"{APP}/default/props.conf": PROPS, f"{APP}/README": b"x"})


# store


def test_put_get_write_once(tmp_path):
    store = PackageStore(tmp_path / "s")
    key = store.put(PKG)
    assert key == hashlib.sha256(PKG).hexdigest()
    path = tmp_path / "s" / f"{key}.tgz"
    assert stat.S_IMODE(path.stat().st_mode) == 0o444
    ino = path.stat().st_ino
    assert store.put(PKG) == key and path.stat().st_ino == ino  # existing key not rewritten
    assert store.get(key) == PKG and store.has(key)
    assert list(store.keys()) == [key] and store.verify_all() == {key: "ok"}
    assert [p.name for p in (tmp_path / "s").iterdir()] == [f"{key}.tgz"]  # no temp left


def test_no_delete_or_overwrite_method():
    names = {n for n in dir(PackageStore) if not n.startswith("__")}
    assert not names & {"delete", "remove", "unlink", "overwrite", "replace", "set", "purge"}


def test_tamper_detected(tmp_path):
    store = PackageStore(tmp_path)
    key = store.put(PKG)
    path = tmp_path / f"{key}.tgz"
    os.chmod(path, 0o644)
    raw = bytearray(path.read_bytes())
    raw[10] ^= 1
    path.write_bytes(bytes(raw))
    with pytest.raises(IntegrityError):
        store.get(key)
    with pytest.raises(IntegrityError):
        store.put(PKG)  # a tampered key is reported, never silently rewritten
    assert store.verify_all() == {key: "mismatch"}


def test_symlinked_key_refused(tmp_path):
    store = PackageStore(tmp_path / "s")
    (tmp_path / "other").write_bytes(PKG)
    key = hashlib.sha256(PKG).hexdigest()
    (tmp_path / "s" / f"{key}.tgz").symlink_to(tmp_path / "other")
    with pytest.raises(OSError):
        store.get(key)


def test_missing_and_bad_key(tmp_path):
    store = PackageStore(tmp_path)
    with pytest.raises(MissingPackage):
        store.get("0" * 64)
    for bad in ("../x", "A" * 64, "0" * 63, "0" * 64 + ".tgz"):
        with pytest.raises(ValueError):
            store.get(bad)


def test_root_symlink_refused(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(ValueError):
        PackageStore(tmp_path / "link")


# viewer


def test_file_list_and_read():
    files = file_list(PKG, APP)
    assert [f["path"] for f in files] == ["README", "default/props.conf"]
    assert files[1]["sha256"] == hashlib.sha256(PROPS).hexdigest()
    assert read_file(PKG, APP, "default/props.conf") == PROPS
    assert package_files(PKG, APP)["default/props.conf"] == PROPS.decode()


@pytest.mark.parametrize(
    "path",
    [
        "../default/props.conf",
        "/default/props.conf",
        "default/../default/props.conf",
        "./default/props.conf",
        "%2e%2e/default/props.conf",
        f"{APP}/default/props.conf",
        "default/props.conf/",
        "default/transforms.conf",
    ],
)
def test_read_file_exact_path_only(path):
    with pytest.raises(PackageRefused):
        read_file(PKG, APP, path)


@pytest.mark.parametrize(
    "members,links",
    [
        ({f"{APP}/../etc/passwd": b"x"}, None),
        ({f"/{APP}/default/props.conf": b"x"}, None),
        ({"TA-other/default/props.conf": b"x"}, None),
        ({f"{APP}/bin/run.py": b"x"}, None),
        ({}, {f"{APP}/default/props.conf": b"/etc/passwd"}),
        ({f"{APP}/lookups/big.csv": b"a" * (1024 * 1024 + 1)}, None),
    ],
)
def test_hostile_members_refused(members, links):
    with pytest.raises(PackageRefused):
        package_bytes(tgz(members, links), APP)


def test_duplicate_member_refused():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for data in (b"a", b"b"):
            info = tarfile.TarInfo(f"{APP}/default/props.conf")
            info.size = 1
            tar.addfile(info, io.BytesIO(data))
    with pytest.raises(PackageRefused):
        package_bytes(buf.getvalue(), APP)


def test_not_an_archive_refused():
    with pytest.raises(PackageRefused):
        package_bytes(b"not a tar", APP)


# compare

V1 = {
    "default/props.conf": b"[acme:fw]\nSHOULD_LINEMERGE = false\nKV_MODE = none\n",
    "README": b"one\n",
    "lookups/a.csv": b"\xff\xfe",
}
V2 = {
    "default/props.conf": b"[acme:fw]\nSHOULD_LINEMERGE = false\nKV_MODE = auto\nTZ = UTC\n",
    "default/tags.conf": b"[eventtype=acme]\nnetwork = enabled\n",
    "README": b"one\n",
    "lookups/a.csv": b"\xff\xfd",
}


def test_compare_files_confs_text():
    out = compare(V1, V2)
    assert out["files"] == [
        {"path": "README", "status": "same"},
        {"path": "default/props.conf", "status": "changed"},
        {"path": "default/tags.conf", "status": "added"},
        {"path": "lookups/a.csv", "status": "changed"},
    ]
    assert out["confs"]["default/props.conf"] == [
        {"stanza": "acme:fw", "key": "KV_MODE", "status": "changed", "from": "none", "to": "auto"},
        {"stanza": "acme:fw", "key": "TZ", "status": "added", "from": None, "to": "UTC"},
    ]
    assert out["confs"]["default/tags.conf"][0]["status"] == "added"
    assert "lookups/a.csv" not in out["text"]  # binary: changed, no rows
    assert out["truncated"] is False
    ops = [r["op"] for r in out["text"]["default/props.conf"]]
    assert ops == ["same", "same", "change", "add"]
    assert not any(
        str(r["from"] or "").startswith(("+", "-", "@@")) for r in out["text"]["default/props.conf"]
    )


def test_compare_either_order():
    a, b = compare(V1, V2), compare(V2, V1)
    swap = {"added": "removed", "removed": "added"}
    assert [swap.get(f["status"], f["status"]) for f in a["files"]] == [
        f["status"] for f in b["files"]
    ]
    for ra, rb in zip(
        a["confs"]["default/props.conf"], b["confs"]["default/props.conf"], strict=True
    ):
        assert (ra["from"], ra["to"]) == (rb["to"], rb["from"])
        assert swap.get(ra["status"], ra["status"]) == rb["status"]
    assert b["text"]["default/props.conf"][-1]["op"] == "remove"


def test_compare_identical():
    out = compare(V1, V1)
    assert {f["status"] for f in out["files"]} == {"same"} and not out["confs"] and not out["text"]


def test_compare_line_cap_truncates_file(monkeypatch):
    from parsemaxxing.ta_store import diff

    monkeypatch.setattr(diff, "MAX_LINES", 3)
    out = compare({"README": b"a\nb\nc\nd\n"}, {"README": b"a\n"})
    assert out["truncated"] is True and out["files"][0]["truncated"] is True
    assert "README" not in out["text"]


def test_compare_row_cap_truncates_later_files(monkeypatch):
    from parsemaxxing.ta_store import diff

    monkeypatch.setattr(diff, "MAX_ROWS", 3)
    out = compare({"README": b"a\nb\n", "README.md": b"x\ny\n"}, {"README": b"a\nc\n"})
    assert out["text"]["README"] and "README.md" not in out["text"]
    assert out["files"][1] == {"path": "README.md", "status": "removed", "truncated": True}
    assert out["truncated"] is True
