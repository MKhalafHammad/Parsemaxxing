"""Adversarial suite for add-on version control (design 7.15, Phase 17b): the write-once store,
the in-memory package viewer and version compare. Extends engine/tests/ta_store (the happy paths
and the first hostile cases live there); synthetic packages only.
"""

import hashlib
import io
import os
import re
import stat
import tarfile
import threading
from pathlib import Path

import pytest

from parsemaxxing.ta_store import IntegrityError, PackageStore
from parsemaxxing.ta_store import store as store_mod
from parsemaxxing.ta_store.diff import compare
from parsemaxxing.ta_store.package_view import (
    MAX_MEMBERS,
    MAX_TOTAL,
    PackageRefused,
    file_list,
    package_bytes,
    read_file,
)

APP = "TA-parsemaxxing-acme-fw"
PROPS = b"[acme:fw]\nSHOULD_LINEMERGE = false\n"
ENGINE = Path(__file__).resolve().parents[2] / "parsemaxxing"


def member(name: str, data: bytes = b"", type_=tarfile.REGTYPE, **attrs) -> tuple:
    return name, data, type_, attrs


def tgz(*members: tuple) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT) as tar:
        for name, data, type_, attrs in members:
            info = tarfile.TarInfo(name)
            info.type = type_
            for k, v in attrs.items():
                setattr(info, k, v)
            if type_ == tarfile.REGTYPE:
                info.size = attrs.get("size", len(data))
                tar.addfile(info, io.BytesIO(data) if data else None)
            else:
                tar.addfile(info)
    return buf.getvalue()


PKG = tgz(member(f"{APP}/default/props.conf", PROPS), member(f"{APP}/README", b"x"))
KEY = hashlib.sha256(PKG).hexdigest()


# --- store: write once ---------------------------------------------------------------------------


def test_concurrent_puts_of_same_key_write_once(tmp_path):
    store = PackageStore(tmp_path)
    keys, errors = [], []
    barrier = threading.Barrier(8)

    def put():
        try:
            barrier.wait()
            keys.append(store.put(PKG))
        except Exception as e:  # noqa: BLE001 - any error fails the assertion below
            errors.append(e)

    threads = [threading.Thread(target=put) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and keys == [KEY] * 8
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"{KEY}.tgz"]  # no temp left
    final = tmp_path / f"{KEY}.tgz"
    assert stat.S_IMODE(final.stat().st_mode) == 0o444 and final.read_bytes() == PKG


def test_race_lost_to_identical_writer(tmp_path, monkeypatch):
    """Another writer links the same bytes between the existence check and our link."""
    store = PackageStore(tmp_path)
    real_link = os.link

    def racing_link(src, dst):
        real_link(src, str(dst) + ".other")
        os.rename(str(dst) + ".other", dst)
        real_link(src, dst)  # FileExistsError, as in a real race

    monkeypatch.setattr(store_mod.os, "link", racing_link)
    assert store.put(PKG) == KEY
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"{KEY}.tgz"]


def test_race_lost_to_different_bytes_is_detected_not_overwritten(tmp_path, monkeypatch):
    store = PackageStore(tmp_path)
    real_link = os.link
    planted = b"planted by another writer"

    def racing_link(src, dst):
        Path(dst).write_bytes(planted)
        real_link(src, dst)

    monkeypatch.setattr(store_mod.os, "link", racing_link)
    with pytest.raises(IntegrityError):
        store.put(PKG)
    assert (tmp_path / f"{KEY}.tgz").read_bytes() == planted  # reported, never rewritten
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".tmp-")]


@pytest.mark.parametrize(
    "planted", [b"", b"other bytes", PKG[:-1], PKG + b"\0", tgz(member(f"{APP}/README", b"y"))]
)
def test_preexisting_different_file_at_key_detected_never_overwritten(tmp_path, planted):
    store = PackageStore(tmp_path)
    final = tmp_path / f"{KEY}.tgz"
    final.write_bytes(planted)
    with pytest.raises(IntegrityError):
        store.put(PKG)
    assert final.read_bytes() == planted
    assert store.verify_all() == {KEY: "mismatch"}


def test_failed_write_leaves_no_temp_and_no_key(tmp_path, monkeypatch):
    store = PackageStore(tmp_path)

    def boom(fd):
        raise OSError("disk full")

    monkeypatch.setattr(store_mod.os, "fsync", boom)
    with pytest.raises(OSError):
        store.put(PKG)
    assert list(tmp_path.iterdir()) == [] and not store.has(KEY)


def test_oversized_package_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod, "MAX_PACKAGE", 10)
    with pytest.raises(ValueError):
        PackageStore(tmp_path).put(b"x" * 11)
    assert list(tmp_path.iterdir()) == []


# --- store: tamper and links ---------------------------------------------------------------------


def _writable(path: Path) -> Path:
    os.chmod(path, 0o644)
    return path


@pytest.mark.parametrize(
    "tamper",
    [
        lambda b: bytes([b[0] ^ 1]) + b[1:],
        lambda b: b[:-1] + bytes([b[-1] ^ 0x80]),
        lambda b: b[: len(b) // 2],
        lambda b: b + b"\n",
        lambda b: b"",
    ],
    ids=["first-byte", "last-byte", "truncated", "appended", "emptied"],
)
def test_tamper_detected_on_read_and_in_verify_all(tmp_path, tamper):
    store = PackageStore(tmp_path)
    other = store.put(tgz(member(f"{APP}/README", b"untouched")))
    key = store.put(PKG)
    path = _writable(tmp_path / f"{key}.tgz")
    path.write_bytes(tamper(path.read_bytes()))
    with pytest.raises(IntegrityError) as e:
        store.get(key)
    assert e.value.key == key
    assert store.verify_all() == {key: "mismatch", other: "ok"}


def test_moved_package_detected(tmp_path):
    """A valid package copied over another key's file is still a mismatch."""
    store = PackageStore(tmp_path)
    a = store.put(PKG)
    b_bytes = tgz(member(f"{APP}/README", b"other version"))
    b = store.put(b_bytes)
    _writable(tmp_path / f"{a}.tgz").write_bytes(b_bytes)
    with pytest.raises(IntegrityError):
        store.get(a)
    assert store.verify_all() == {a: "mismatch", b: "ok"}


def test_symlink_at_key_refused_everywhere(tmp_path):
    root = tmp_path / "s"
    store = PackageStore(root)
    outside = tmp_path / "outside.tgz"
    outside.write_bytes(PKG)  # even the right bytes are refused through a link
    (root / f"{KEY}.tgz").symlink_to(outside)
    with pytest.raises(OSError):
        store.get(KEY)
    with pytest.raises(OSError):
        store.put(PKG)
    assert store.verify_all() == {KEY: "mismatch"}
    assert outside.read_bytes() == PKG and (root / f"{KEY}.tgz").is_symlink()


def test_dangling_symlink_at_key_never_written_through(tmp_path):
    root = tmp_path / "s"
    store = PackageStore(root)
    target = tmp_path / "would-be-created.tgz"
    (root / f"{KEY}.tgz").symlink_to(target)
    with pytest.raises(OSError):
        store.put(PKG)
    assert not target.exists()


def test_directory_at_key_is_mismatch(tmp_path):
    store = PackageStore(tmp_path)
    (tmp_path / f"{KEY}.tgz").mkdir()
    assert store.verify_all() == {KEY: "mismatch"}


def test_fifo_at_key_is_mismatch_not_a_hang(tmp_path):
    store = PackageStore(tmp_path)
    fifo = tmp_path / f"{KEY}.tgz"
    os.mkfifo(fifo)
    result = {}
    t = threading.Thread(target=lambda: result.update(store.verify_all()), daemon=True)
    t.start()
    t.join(3)
    if t.is_alive():  # release the blocked open so the thread ends
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        t.join(3)
        pytest.fail("verify_all blocked on a FIFO at a key path")
    assert result == {KEY: "mismatch"}


def test_temp_and_foreign_files_never_listed_as_keys(tmp_path):
    store = PackageStore(tmp_path)
    key = store.put(PKG)
    for name in (
        ".tmp-" + "0" * 32,
        f".tmp-{key}.tgz",
        f"{key}.tgz.tmp",
        f".{key}.tgz",
        key,
        f"{key.upper()}.tgz",
        f"{key[:-1]}.tgz",
        f"{key}0.tgz",
        f"{key}.tar.gz",
        "README",
    ):
        (tmp_path / name).write_bytes(b"x")
    assert list(store.keys()) == [key]
    assert store.verify_all() == {key: "ok"}


def test_store_public_surface_is_read_and_put_only():
    public = {n for n in vars(PackageStore) if not n.startswith("_")}
    assert public == {"put", "get", "has", "keys", "verify_all"}
    module_public = {
        n for n in vars(store_mod) if not n.startswith("_") and callable(vars(store_mod)[n])
    }
    assert not {
        n
        for n in module_public
        if re.search(r"(?i)del|remov|unlink|purge|overwrite|rename|replace|prune|clean", n)
    }


# --- grep: nothing deletes stored packages or registry rows --------------------------------------

# Every file-removal or rename call in engine code, by (file, exact stripped line). None of them
# may touch the package store; a new one fails here until it is reviewed and listed. The store's
# only removal is its own temp file.
FILE_REMOVALS = {
    ("ta_store/store.py", "temp.unlink(missing_ok=True)  # the temp name only, never a stored key"),
    ("orchestrator/run.py", "p.unlink(missing_ok=True)"),  # built test packages
    ("orchestrator/update.py", "p.unlink(missing_ok=True)"),  # built test packages
    ("orchestrator/promote.py", "real.path.unlink(missing_ok=True)"),  # packages_dir build
    ("orchestrator/promote.py", "pkg.path.unlink(missing_ok=True)"),  # packages_dir rebuild
    ("orchestrator/cim_library.py", "path.unlink(missing_ok=True)"),  # packages_dir CIM copy
    (  # runs-dir record files (_write_nofollow), never the store
        "orchestrator/promote.py",
        "os.replace(tmp, path)  # atomic: a crash leaves the old or the new file, never half",
    ),
    ("orchestrator/caps.py", "os.replace(tmp, day)"),  # daily ingest counter
    ("ledger/backup.py", "path.unlink(missing_ok=True)"),  # a failed backup file
    ("ledger/backup.py", "sidecar(path).unlink(missing_ok=True)"),
    ("ledger/backup.py", "p.unlink()"),  # prune: backup names only
    ("ledger/backup.py", "sidecar(p).unlink(missing_ok=True)"),
    ("auth/service.py", "path.unlink(missing_ok=True)"),  # setup token file
    ("auth/routes.py", "request.app.state.setup_token_path.unlink(missing_ok=True)"),
    ("tools/probes/probe_formats.py", "os.unlink(path)"),  # lab probes, temp files
    ("tools/probes/probe_update.py", "package.unlink(missing_ok=True)"),
    ("tools/probes/probe_overlay.py", "os.unlink(p)"),
    ("tools/probes/probe_install.py", "package.unlink(missing_ok=True)"),
}
REMOVAL = re.compile(
    r"\.unlink\(|\bos\.remove\(|\brmtree\(|\.rmdir\(|\bos\.rmdir\(|\bos\.removedirs\(|"
    r"\bos\.replace\(|\bos\.rename\(|\bos\.renames\(|\.rename\(|\bshutil\.move\(|\.truncate\("
)


def _engine_lines(suffixes: tuple[str, ...]):
    for path in sorted(ENGINE.rglob("*")):
        if path.suffix in suffixes and "__pycache__" not in path.parts:
            rel = path.relative_to(ENGINE).as_posix()
            for line in path.read_text(encoding="utf-8").splitlines():
                yield rel, line.strip()


def test_every_file_removal_in_engine_code_is_reviewed():
    found = {(rel, line) for rel, line in _engine_lines((".py",)) if REMOVAL.search(line)}
    assert found - FILE_REMOVALS == set(), "new file removal: review it against the store"
    assert FILE_REMOVALS - found == set(), "allow-list entry no longer exists: remove it"


def test_store_package_has_one_removal_and_no_writable_chmod():
    lines = [(rel, line) for rel, line in _engine_lines((".py",)) if rel.startswith("ta_store/")]
    assert [x for x in lines if REMOVAL.search(x[1])] == [
        (
            "ta_store/store.py",
            "temp.unlink(missing_ok=True)  # the temp name only, never a stored key",
        )
    ]
    chmods = [line for _, line in lines if "chmod(" in line]
    assert chmods == ["os.chmod(final, 0o444)"]
    assert not [
        line
        for _, line in lines
        if re.search(r"O_TRUNC|O_APPEND|\"w\"|'w'|\"wb\"|'r\+", line)
        and 'os.fdopen(fd, "wb")' not in line
    ]


def test_store_root_never_used_with_a_removal():
    """No module that knows the store root also removes, renames or truncates through it."""
    for rel, line in _engine_lines((".py",)):
        if re.search(r"store_root|ta_store_dir|PackageStore\(|\.root\b", line):
            assert not REMOVAL.search(line), f"{rel}: {line}"
            assert "chmod" not in line, f"{rel}: {line}"


REGISTRY = r"(?:ta_versions|ta_artifacts|ta_events)"
SQL_DESTROY = re.compile(
    rf"(?i)\bdelete\s+from\s+(?:only\s+)?{REGISTRY}\b|\btruncate\s+(?:table\s+)?(?:only\s+)?"
    rf"[\w, ]*{REGISTRY}\b|\bdrop\s+table\s+(?:if\s+exists\s+)?{REGISTRY}\b|"
    rf"\bupdate\s+(?:only\s+)?ta_artifacts\b|\balter\s+table\s+{REGISTRY}\s+disable\s+trigger|"
    rf"\bdrop\s+trigger\s+(?:if\s+exists\s+)?{REGISTRY}_no_\w+\s+on\s+{REGISTRY}\s*;\s*$"
)


def test_no_engine_sql_deletes_registry_rows():
    hits = [
        (rel, line)
        for rel, line in _engine_lines((".py", ".sql"))
        if SQL_DESTROY.search(line) and not line.startswith("CREATE TRIGGER")
    ]
    # migrations drop and recreate their own append-only triggers on the next line (idempotent)
    allowed = {
        (
            "ledger/migrations/012_addon_versions.sql",
            "DROP TRIGGER IF EXISTS ta_artifacts_no_update ON ta_artifacts;",
        ),
        (
            "ledger/migrations/012_addon_versions.sql",
            "DROP TRIGGER IF EXISTS ta_artifacts_no_truncate ON ta_artifacts;",
        ),
    }
    allowed |= {
        h
        for h in hits
        if h[0] == "ledger/migrations/003_ta_registry.sql"
        and h[1].startswith("DROP TRIGGER IF EXISTS")
    }
    assert set(hits) - allowed == set()


def test_sql_grep_catches_what_it_should():
    for bad in (
        "DELETE FROM ta_versions WHERE app = %s",
        "delete from ta_artifacts",
        "TRUNCATE ta_events",
        "TRUNCATE TABLE jobs, ta_artifacts",
        "DROP TABLE IF EXISTS ta_versions",
        "UPDATE ta_artifacts SET sha256 = %s",
        "ALTER TABLE ta_artifacts DISABLE TRIGGER ALL",
    ):
        assert SQL_DESTROY.search(bad), bad
    assert not SQL_DESTROY.search("DELETE FROM nodes WHERE id = %s")
    assert REMOVAL.search("shutil.rmtree(root)") and REMOVAL.search("Path(x).unlink()")


# --- viewer: requested paths ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/",
        ".",
        "..",
        "../README",
        "../../etc/passwd",
        "/etc/passwd",
        "//default/props.conf",
        "default//props.conf",
        "default/./props.conf",
        "%2e%2e/README",
        "%2E%2E%2FREADME",
        "default%2fprops.conf",
        "..%2fREADME",
        "%252e%252e/README",
        "default\\props.conf",
        "..\\README",
        "\\default\\props.conf",
        "C:\\default\\props.conf",
        "default\uff0fprops.conf",  # fullwidth solidus
        "default\u2215props.conf",  # division slash
        "\uff44efault/props.conf",  # fullwidth d
        "default/props\u2024conf",  # one dot leader
        "README\u200b",  # zero-width space
        "DEFAULT/props.conf",
        " default/props.conf",
        "default/props.conf ",
        "default/props.conf\x00",
        "default/props.conf\n",
        "default/props.conf/",
        "default/",
        "README/",
        f"{APP}/README",
        f"../{APP}/README",
        "TA-parsemaxxing-globex-fw/default/props.conf",
        "metadata/default.meta",
        "default/props.conf.bak",
        "file:///etc/passwd",
    ],
)
def test_viewer_refuses_paths_not_listed(path):
    with pytest.raises(PackageRefused):
        read_file(PKG, APP, path)


@pytest.mark.parametrize("path", [None, b"README", ["README"], {"README": 1}, 0, ("README",)])
def test_viewer_refuses_non_string_paths(path):
    with pytest.raises(PackageRefused):
        read_file(PKG, APP, path)


@pytest.mark.parametrize(
    "app", ["", ".", "..", "TA-parsemaxxing-acme-fw/", "../TA-parsemaxxing-acme-fw", "a/b"]
)
def test_viewer_refuses_bad_app_names(app):
    with pytest.raises(PackageRefused):
        package_bytes(PKG, app)


def test_viewer_refuses_other_app_reading_this_package():
    for other in (
        "TA-parsemaxxing-globex-fw",
        "TA-parsemaxxing-acme-f",
        "TA-parsemaxxing-acme-fw-x",
    ):
        with pytest.raises(PackageRefused):
            file_list(PKG, other)


# --- viewer: hostile members ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        member(f"{APP}/default/props.conf", type_=tarfile.SYMTYPE, linkname="/etc/passwd"),
        member(f"{APP}/default/props.conf", type_=tarfile.SYMTYPE, linkname="../../x"),
        member(f"{APP}/default/props.conf", type_=tarfile.LNKTYPE, linkname=f"{APP}/README"),
        member(f"{APP}/default/props.conf", type_=tarfile.LNKTYPE, linkname="/etc/shadow"),
        member(f"{APP}/default/props.conf", type_=tarfile.CHRTYPE, devmajor=1, devminor=3),
        member(f"{APP}/default/props.conf", type_=tarfile.BLKTYPE, devmajor=8, devminor=0),
        member(f"{APP}/default/props.conf", type_=tarfile.FIFOTYPE),
        member(f"{APP}/default", type_=tarfile.DIRTYPE),
        member(f"{APP}/default/props.conf", type_=tarfile.DIRTYPE),
        member(f"{APP}", type_=tarfile.DIRTYPE),
        member(f"{APP}/../etc/passwd", b"x"),
        member(f"{APP}/default/../default/props.conf", b"x"),
        member(f"{APP}/./default/props.conf", b"x"),
        member(f"{APP}//default/props.conf", b"x"),
        member(f"./{APP}/default/props.conf", b"x"),
        member(f"/{APP}/default/props.conf", b"x"),
        member(f"{APP}\\default\\props.conf", b"x"),
        member(f"{APP}/default\\props.conf", b"x"),
        member(f"{APP}/default/inputs.conf", b"x"),
        member(f"{APP}/local/props.conf", b"x"),
        member(f"{APP}/bin/run.sh", b"x"),
        member(f"{APP}/lookups/A.csv", b"x"),
        member(f"{APP}/lookups/../a.csv", b"x"),
        member("TA-parsemaxxing-globex-fw/default/props.conf", b"x"),
        member(f"{APP}-evil/default/props.conf", b"x"),
        member(f"{APP}x/README", b"x"),
        member("README", b"x"),
        # a pax header renaming a harmless member outside the app
        member(f"{APP}/README", b"x", pax_headers={"path": f"{APP}/../../etc/cron.d/x"}),
        member(f"{APP}/README", b"x", pax_headers={"path": "/etc/passwd"}),
    ],
)
def test_hostile_member_refuses_the_whole_package(bad):
    data = tgz(member(f"{APP}/README.md", b"ok"), bad)
    with pytest.raises(PackageRefused):
        package_bytes(data, APP)
    with pytest.raises(PackageRefused):
        read_file(data, APP, "README.md")  # one bad member: nothing is served


def test_long_gnu_name_outside_app_refused():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tar:
        info = tarfile.TarInfo(f"{APP}/" + "../" * 60 + "etc/passwd")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(PackageRefused):
        package_bytes(buf.getvalue(), APP)


@pytest.mark.parametrize(
    "first,second",
    [
        (f"{APP}/default/props.conf", f"{APP}/default/props.conf"),
        (f"{APP}/README", f"{APP}/README"),
        (f"{APP}/lookups/a.csv", f"{APP}/lookups/a.csv"),
    ],
)
def test_duplicate_members_refused_regardless_of_order(first, second):
    for data in (
        tgz(member(first, b"old"), member(second, b"new")),
        tgz(member(first, b"new"), member(f"{APP}/README.md", b"m"), member(second, b"old")),
    ):
        with pytest.raises(PackageRefused):
            package_bytes(data, APP)


def test_member_declaring_a_huge_size_refused_without_reading():
    data = tgz(member(f"{APP}/lookups/a.csv", size=10**11))
    with pytest.raises(PackageRefused):
        package_bytes(data, APP)


def test_gzip_bomb_total_cap():
    """Members each under the file cap whose sum passes the total cap (compresses to ~10 KB)."""
    each = 1024 * 1024
    n = MAX_TOTAL // each + 1
    data = tgz(*(member(f"{APP}/lookups/f{i}.csv", b"\0" * each) for i in range(n)))
    assert len(data) < 200_000
    with pytest.raises(PackageRefused):
        package_bytes(data, APP)


def test_member_count_cap_boundary():
    names = [f"{APP}/lookups/f{i}.csv" for i in range(MAX_MEMBERS + 1)]
    assert (
        len(package_bytes(tgz(*(member(n, b"a") for n in names[:MAX_MEMBERS])), APP)) == MAX_MEMBERS
    )
    with pytest.raises(PackageRefused):
        package_bytes(tgz(*(member(n, b"a") for n in names)), APP)


def test_header_size_lying_short_refused():
    raw = bytearray(tgz(member(f"{APP}/README", b"x" * 600)))
    import gzip

    tar = bytearray(gzip.decompress(bytes(raw)))
    data = gzip.compress(bytes(tar[:700]))  # cut inside the member data
    with pytest.raises(PackageRefused):
        package_bytes(data, APP)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not a tar",
        b"\x1f\x8b" + b"\0" * 20,  # gzip magic, broken stream
        b"PK\x03\x04" + b"\0" * 40,  # a zip header
        __import__("gzip").compress(b"plain text, not a tar archive " * 50),
    ],
)
def test_non_tar_input_refused(data):
    with pytest.raises(PackageRefused):
        package_bytes(data, APP)


# --- compare -------------------------------------------------------------------------------------

V1 = {
    "default/props.conf": (
        b"[acme:fw]\nSHOULD_LINEMERGE = false\nKV_MODE = none\n[acme:old]\nTZ = UTC\n"
    ),
    "default/app.conf": b"[launcher]\nversion = 1.0.0\n",
    "README": b"one\ntwo\nthree\n",
    "lookups/bin.csv": b"\xff\xfe\x00a",
}
V2 = {  # adjacent: KV_MODE changed, a stanza added empty, acme:old removed
    "default/props.conf": (
        b"[acme:fw]\nSHOULD_LINEMERGE = false\nKV_MODE = auto\nTZ = UTC\n[acme:empty]\n"
    ),
    "default/app.conf": b"[launcher]\nversion = 1.1.0\n",
    "README": b"one\n2\nthree\nfour\n",
    "lookups/bin.csv": b"\xff\xfe\x00b",
    "default/tags.conf": b"[eventtype=acme_fw]\nnetwork = enabled\n",
}
V3 = {  # KV_MODE back to none, TZ gone, tags gone, empty stanza gone, a new key
    "default/props.conf": (
        b"[acme:fw]\nSHOULD_LINEMERGE = false\nKV_MODE = none\nTRUNCATE = 10000\n"
    ),
    "default/app.conf": b"[launcher]\nversion = 1.2.0\n",
    "README": b"one\ntwo\nthree\n",
    "lookups/bin.csv": b"\xff\xfe\x00a",
}
VERSIONS = {"1.0.0": V1, "1.1.0": V2, "1.2.0": V3, "1.3.0": dict(V1)}  # 1.3.0: revert to 1.0.0


def _independent_settings(raw: bytes) -> dict[tuple[str, str], str]:
    """A setting-level reading written for the test, not the gate's parser."""
    out, stanza = {}, None
    for line in raw.decode().split("\n"):
        m = re.fullmatch(r"\[(.*)\]", line)
        if m:
            stanza = m.group(1)
            out[(stanza, None)] = None
        elif " = " in line:
            k, v = line.split(" = ", 1)
            out[(stanza, k)] = v
    return out


def _independent_diff(a: dict, b: dict) -> set[tuple]:
    rows = set()
    for path in a.keys() | b.keys():
        if not path.endswith(".conf"):
            continue
        sa, sb = _independent_settings(a.get(path, b"")), _independent_settings(b.get(path, b""))
        stanzas_a = {s for s, k in sa if k is None}
        stanzas_b = {s for s, k in sb if k is None}
        for s, k in sa.keys() | sb.keys():
            if k is None:
                empty_a = not any(st == s and kk for st, kk in sa)
                empty_b = not any(st == s and kk for st, kk in sb)
                if (s in stanzas_a) != (s in stanzas_b) and (empty_a and empty_b):
                    rows.add((path, s, None, "added" if s in stanzas_b else "removed", None, None))
                continue
            f, t = sa.get((s, k)), sb.get((s, k))
            if f != t:
                st = "added" if f is None else "removed" if t is None else "changed"
                rows.add((path, s, k, st, f, t))
    return rows


def _rows(out: dict) -> set[tuple]:
    return {
        (p, r["stanza"], r["key"], r["status"], r["from"], r["to"])
        for p, rs in out["confs"].items()
        for r in rs
    }


PAIRS = [(a, b) for a in VERSIONS for b in VERSIONS if a != b]


@pytest.mark.parametrize("a,b", PAIRS)
def test_compare_matches_independent_setting_diff(a, b):
    assert _rows(compare(VERSIONS[a], VERSIONS[b])) == _independent_diff(VERSIONS[a], VERSIONS[b])


SWAP = {"added": "removed", "removed": "added", "add": "remove", "remove": "add"}


@pytest.mark.parametrize("a,b", PAIRS)
def test_compare_reversed_is_the_mirror(a, b):
    fwd, rev = compare(VERSIONS[a], VERSIONS[b]), compare(VERSIONS[b], VERSIONS[a])
    assert [(f["path"], SWAP.get(f["status"], f["status"])) for f in fwd["files"]] == [
        (f["path"], f["status"]) for f in rev["files"]
    ]
    assert {(p, s, k, SWAP.get(st, st), t, f) for p, s, k, st, f, t in _rows(fwd)} == _rows(rev)
    assert fwd["text"].keys() == rev["text"].keys()
    for path, rows in fwd["text"].items():
        mirrored = sorted(
            (SWAP.get(r["op"], r["op"]), r["to_no"], r["from_no"], r["to"], r["from"]) for r in rows
        )
        got = sorted(
            (r["op"], r["from_no"], r["to_no"], r["from"], r["to"]) for r in rev["text"][path]
        )
        assert mirrored == got


def test_compare_non_adjacent_skips_intermediate_changes():
    rows = compare(V1, V3)["confs"]["default/props.conf"]
    assert rows == [
        {"stanza": "acme:fw", "key": "TRUNCATE", "status": "added", "from": None, "to": "10000"},
        {"stanza": "acme:old", "key": "TZ", "status": "removed", "from": "UTC", "to": None},
    ]  # KV_MODE went none -> auto -> none: no row; acme:empty came and went: no row
    files = {f["path"]: f["status"] for f in compare(V1, V3)["files"]}
    assert files["README"] == "same" and files["lookups/bin.csv"] == "same"
    assert "default/tags.conf" not in files


def test_compare_across_revert():
    assert {f["status"] for f in compare(V1, VERSIONS["1.3.0"])["files"]} == {"same"}
    assert compare(V2, VERSIONS["1.3.0"]) == compare(V2, V1)


def test_compare_empty_stanza_added_and_removed():
    rows = compare(V1, V2)["confs"]["default/props.conf"]
    assert {
        "stanza": "acme:empty",
        "key": None,
        "status": "added",
        "from": None,
        "to": None,
    } in rows
    back = compare(V2, V3)["confs"]["default/props.conf"]
    assert {
        "stanza": "acme:empty",
        "key": None,
        "status": "removed",
        "from": None,
        "to": None,
    } in back


def test_compare_binary_files():
    a = {"lookups/x.csv": b"\xff\x00", "default/props.conf": b"[s]\nA = 1\n"}
    b = {"lookups/x.csv": b"\xfe\x00", "default/props.conf": b"[s]\nA = \xff\n"}
    out = compare(a, b)
    assert out["files"] == [
        {"path": "default/props.conf", "status": "changed"},
        {"path": "lookups/x.csv", "status": "changed"},
    ]
    assert out["confs"] == {} and out["text"] == {}  # binary or non-UTF-8: no rows, no crash
    gone = compare(a, {})
    assert {f["status"] for f in gone["files"]} == {"removed"}
    assert "lookups/x.csv" not in gone["text"]


def test_compare_identical_and_empty():
    assert compare({}, {}) == {"files": [], "confs": {}, "text": {}, "truncated": False}
    for v in VERSIONS.values():
        out = compare(v, dict(v))
        assert {f["status"] for f in out["files"]} == {"same"}
        assert out["confs"] == {} and out["text"] == {}


def test_compare_text_rows_never_diff_markup():
    hostile = {"README": b"+++ b/x\n@@ -1 +1 @@\n<script>alert(1)</script>\n"}
    out = compare({"README": b"line\n"}, hostile)
    assert [r["to"] for r in out["text"]["README"] if r["to"]] == [
        "+++ b/x",
        "@@ -1 +1 @@",
        "<script>alert(1)</script>",
    ]  # raw data in fields, the UI escapes it; no markers added by compare


def test_empty_archive_lists_no_files():
    """End-of-archive blocks only (anything after them is ignored): an empty list, not a crash."""
    assert package_bytes(b"\0" * 1024 + b"trailing", APP) == {}
