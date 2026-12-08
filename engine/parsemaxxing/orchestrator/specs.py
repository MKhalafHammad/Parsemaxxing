"""Spec bundles: which .conf keys each Splunk version knows (design 7.12, Phase 17c; migration 013).

- `upload_bundle`: an admin's `specs.tgz` (or the archive `collect_from_sandbox` builds),
  parsed by `guardrails.spec_keys.read_bundle` in memory, into the insert-only `spec_bundles`
  and `spec_keys`. One bundle per Splunk version: the same bytes again change nothing, other
  bytes for a stored version are refused. The archive itself is not kept (only its keys).
- `collect_from_sandbox`: reads the sandbox's read-only mounted `$SPLUNK_HOME/etc`
  (`PARSEMAXXING_SPLUNK_SPECS_DIR`): only `system/README/*.conf.spec`,
  `system/default/props.conf` and `splunk.version`, regular files only (never a link).
- `key_table`: the gate's key table for exactly one Splunk version, or None (then the key check
  is skipped and says so).
"""

import io
import os
import re
import stat
import tarfile
from pathlib import Path

import psycopg

from parsemaxxing.guardrails.spec_keys import (
    DEFAULT_PROPS,
    MAX_SPEC_BYTES,
    SPEC_FILE,
    VERSION_FILE,
    KeyTable,
    SpecKey,
    SpecRefused,
    read_bundle,
)
from parsemaxxing.tools.safe_tar import MAX_MEMBERS, MAX_TOTAL


class BundleConflict(Exception):
    def __init__(self, version: str, sha256: str):
        super().__init__(
            f"a spec bundle for Splunk {version} is already stored with a different SHA-256 "
            f"({sha256[:12]}…)"
        )
        self.version, self.sha256 = version, sha256


class VersionMismatch(Exception):
    """The bundle is for another Splunk version than the one the admin expected."""

    def __init__(self, version: str, expected: str):
        super().__init__(
            f"This bundle is for Splunk {version}; the expected version is {expected}."
        )
        self.version, self.expected = version, expected


class MountMissing(Exception):
    """The sandbox's Splunk files are not mounted into the engine."""


def bundle_row(conn: psycopg.Connection, version: str) -> dict | None:
    return conn.execute(
        "SELECT version, sha256, uploaded_by, uploaded_at, source, keys"
        " FROM spec_bundles WHERE version = %s",
        (version,),
    ).fetchone()


def upload_bundle(
    conn: psycopg.Connection,
    data: bytes,
    by: str,
    source: str = "upload",
    expected_version: str | None = None,
) -> dict:
    """Store a bundle once. {"version", "sha256", "keys", "created", ...}; raises SpecRefused or
    BundleConflict."""
    bundle = read_bundle(data)
    if expected_version is not None and bundle.version != expected_version:
        raise VersionMismatch(bundle.version, expected_version)  # nothing saved
    existing = bundle_row(conn, bundle.version)
    if existing is not None:
        if existing["sha256"] != bundle.sha256:
            raise BundleConflict(bundle.version, existing["sha256"])
        return {**bundle_summary(conn, bundle.version), "created": False}
    unique: dict[tuple[str, str, str], SpecKey] = {}
    for k in bundle.keys:
        unique.setdefault((k.file, k.stanza, k.key), k)
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO spec_bundles (version, sha256, uploaded_by, source, keys)"
                " VALUES (%s, %s, %s, %s, %s)",
                (bundle.version, bundle.sha256, by[:200], source, len(unique)),
            )
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO spec_keys (version, file, stanza, key, type, default_value,"
                    " description, deprecated) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        (
                            bundle.version,
                            k.file,
                            k.stanza[:200],
                            k.key[:200],
                            k.type[:500],
                            k.default_value[:500] if k.default_value is not None else None,
                            k.description[:4200],
                            k.deprecated,
                        )
                        for k in unique.values()
                    ],
                )
    except psycopg.errors.UniqueViolation:  # a concurrent upload of the same version won
        row = bundle_row(conn, bundle.version)
        if row is None or row["sha256"] != bundle.sha256:
            raise BundleConflict(bundle.version, row["sha256"] if row else "") from None
        return {**bundle_summary(conn, bundle.version), "created": False}
    return {**bundle_summary(conn, bundle.version), "created": True}


def _read_regular(path: Path, cap: int) -> bytes:
    """A regular file's bytes, never through a link, at most `cap` bytes."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise SpecRefused(f"{path.name} is not a regular file")
        data = f.read(cap + 1)
    if len(data) > cap:
        raise SpecRefused(f"{path.name} is larger than {cap} bytes")
    return data


def collect_archive(root: Path | None) -> bytes:
    """The spec bundle archive from a mounted `$SPLUNK_HOME/etc` (only the files a bundle
    holds), built in memory. No path component may be a link, and at most MAX_TOTAL bytes
    are read in total."""
    if root is None or not root.is_dir() or root.is_symlink():
        raise MountMissing("the sandbox's Splunk files are not mounted")
    system, readme = root / "system", root / "system" / "README"
    default = system / "default"
    if any(p.is_symlink() for p in (system, readme, default)):
        raise SpecRefused("a linked folder in the sandbox's Splunk files is never followed")
    if not readme.is_dir() or not (root / VERSION_FILE).exists():
        raise MountMissing("the sandbox's Splunk files are not mounted")
    files: dict[str, bytes] = {VERSION_FILE: _read_regular(root / VERSION_FILE, 4096)}
    total = len(files[VERSION_FILE])

    def take(name: str, path: Path) -> None:
        nonlocal total
        data = _read_regular(path, min(MAX_SPEC_BYTES, MAX_TOTAL - total))
        total += len(data)
        files[name] = data

    try:
        for entry in sorted(os.listdir(readme))[:MAX_MEMBERS]:
            name = f"system/README/{entry}"
            if SPEC_FILE.fullmatch(name) and not (readme / entry).is_symlink():
                take(name, readme / entry)
        props = default / "props.conf"
        if props.exists() and not props.is_symlink():
            take(DEFAULT_PROPS, props)
    except SpecRefused:
        if total >= MAX_TOTAL - MAX_SPEC_BYTES:
            raise SpecRefused(
                f"the spec files are larger than {MAX_TOTAL} bytes in total"
            ) from None
        raise
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o444, 0
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def collect_from_sandbox(conn: psycopg.Connection, root: Path | None, by: str) -> dict:
    return upload_bundle(conn, collect_archive(root), by, source="sandbox")


def key_table(conn: psycopg.Connection, version: str | None) -> KeyTable | None:
    if not version or bundle_row(conn, version) is None:
        return None
    rows = conn.execute(
        "SELECT file, stanza, key, type, default_value, deprecated FROM spec_keys"
        " WHERE version = %s",
        (version,),
    ).fetchall()
    keys = [
        SpecKey(
            r["file"],
            r["stanza"],
            r["key"],
            r["type"],
            r["default_value"],
            deprecated=r["deprecated"],
            version=version,
        )
        for r in rows
    ]
    return KeyTable(version, keys)


def bundle_summary(conn: psycopg.Connection, version: str) -> dict | None:
    row = bundle_row(conn, version)
    if row is None:
        return None
    files = conn.execute(
        "SELECT file, count(*) AS keys, count(*) FILTER (WHERE deprecated) AS deprecated"
        " FROM spec_keys WHERE version = %s GROUP BY file ORDER BY file",
        (version,),
    ).fetchall()
    return {
        "version": row["version"],
        "sha256": row["sha256"],
        "source": row["source"],
        "uploaded_by": row["uploaded_by"],
        "uploaded_at": row["uploaded_at"].isoformat(),
        "keys": row["keys"],
        "files": [dict(f) for f in files],
    }


def _semver(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def bundles(conn: psycopg.Connection) -> list[dict]:
    versions = [r["version"] for r in conn.execute("SELECT version FROM spec_bundles").fetchall()]
    return [bundle_summary(conn, v) for v in sorted(versions, key=_semver, reverse=True)]


def sandbox_version(conn: psycopg.Connection) -> str | None:
    """The Splunk version of the newest bundle collected from the sandbox, if any."""
    rows = conn.execute("SELECT version FROM spec_bundles WHERE source = 'sandbox'").fetchall()
    return max((r["version"] for r in rows), key=_semver, default=None)
