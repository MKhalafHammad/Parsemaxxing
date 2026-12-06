"""The add-on registry over HTTP (design 7.15, Phase 17b). Mounted by api/app.py.

- Reads are Viewer: list, versions, one version with its files, a file, compare, download and
  SHA256SUMS. Downloads are audited (`downloaded` registry event and an auth_events row).
- Deprecate / undeprecate need an admin session; revert needs an admin (an API token too, so
  `parsemaxxing rollback` works). All three are audited, refused ones too.
- Versions are never deleted or rewritten: deprecation is a `ta_events` row, a revert installs a
  stored version's bytes and leaves every newer version registered and downloadable.
- Every package read goes through `promote.stored_package`, which verifies the hash: a failure
  is a 409 "integrity failed", an `integrity_failed` event and an audit alert.
- File paths are matched against the version's own file list (ta_store.package_view), never
  joined onto a filesystem path. An unknown add-on or version is a 404.
"""

import csv
import hashlib
import io
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field

from parsemaxxing.api.llm_api import _audited
from parsemaxxing.auth import events as audit
from parsemaxxing.auth.policy import Admin, AdminSession, StoreDep, Viewer, client_ip
from parsemaxxing.ledger import store as db
from parsemaxxing.orchestrator import promote, store_migration
from parsemaxxing.ta_store import PackageStore
from parsemaxxing.ta_store.package_view import PackageRefused, file_list, package_bytes, read_file
from parsemaxxing.tools.splunk_client import SplunkClient, SplunkError

log = logging.getLogger("parsemaxxing.api.addons")
router = APIRouter()
# Pydantic's patterns use the Rust regex engine, where "$" is the end of the text only (a
# trailing newline is refused; tested in test_addons_api.py).
APP_RE = r"^TA-(parsemaxxing|parsewright)-[a-z0-9_:-]+$"
VERSION_RE = r"^\d{1,6}\.\d{1,6}\.\d{1,6}$"
AppPath = Annotated[str, PathParam(pattern=APP_RE, max_length=120)]
VersionPath = Annotated[str, PathParam(pattern=VERSION_RE, max_length=20)]
FilePath = Annotated[str, PathParam(max_length=200)]
VersionQuery = Annotated[str, Query(pattern=VERSION_RE, max_length=20)]
Reason = Annotated[str, Field(min_length=1, max_length=500, pattern=r"^[^\x00-\x1f\x7f]+$")]
PHASE_18 = "Reverting a production environment arrives with the deployment pipeline (Phase 18)"
KINDS = ("promoted", "tested")


def _settings(request: Request):
    return request.app.state.settings


def _ta(store: db.Store, app: str) -> dict:
    ta = store.ta(app)  # a legacy name passes only when it is in the registry
    if ta is None:
        raise HTTPException(404, "no such add-on")
    return ta


def _version(store: db.Store, app: str, version: str) -> dict:
    v = next((r for r in store.ta_versions(app) if r["version"] == version), None)
    if v is None:
        raise HTTPException(404, "no such version of this add-on")
    return v


def _read(request: Request, store: db.Store, who, app: str, version: str, kind: str) -> bytes:
    """A stored package, hash-verified (stored_package raises the integrity alert)."""
    try:
        return promote.stored_package(
            store, _settings(request).store_root, app, version, kind, who, client_ip(request)
        )
    except promote.IntegrityFailed:
        raise HTTPException(409, "integrity failed") from None
    except promote.MissingArtifact:
        raise HTTPException(409, "package missing") from None


def record_download(store: db.Store, who, request: Request, app: str, version: str, kind: str):
    """The `downloaded` registry event and the `ta_download` audit row of a package download."""
    sha = store.artifact(app, version, kind)["sha256"]
    store.ta_event(
        app, "downloaded", {"version": version, "kind": kind, "sha256": sha, "by": who.username}
    )
    audit.record(
        store.conn,
        "ta_download",
        "success",
        who.username,
        who.user_id,
        client_ip(request),
        app=app,
        version=version,
        kind=kind,
    )
    return sha


def _files(request, store, who, app: str, version: str) -> dict[str, bytes]:
    data = _read(request, store, who, app, version, "promoted")
    try:
        return package_bytes(data, app)
    except PackageRefused:
        raise HTTPException(409, "the stored package breaks the package rules") from None


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _parents(store: db.Store, app: str, versions: list[dict]) -> dict[str, str | None]:
    """Each version's parent: its own column (17b), else the version the registry was at when
    it was registered (v1, from the `updated` history)."""
    updated = {
        e["data"].get("to"): e["data"].get("from")
        for e in store.ta_events(app, ("updated",), limit=100_000)
    }
    return {v["version"]: v["parent_version"] or updated.get(v["version"]) for v in versions}


def _states(store: db.Store, app: str, versions: list[dict], root) -> dict[str, dict]:
    """Per version: integrity (missing / failed / unchecked) and regression set state."""
    pkgs = PackageStore(root)
    arts: dict[tuple[str, str], dict] = {(a["version"], a["kind"]): a for a in store.artifacts(app)}
    # shortcut: a recorded integrity failure stays shown until the store is restored and the
    # version read again cleanly is recorded too (no such event yet); upgrade with Phase 18.
    failed = {
        e["data"].get("version") for e in store.ta_events(app, ("integrity_failed",), 100_000)
    }
    out = {}
    for v in versions:
        art = arts.get((v["version"], "promoted"))
        if art is None or not pkgs.has(art["sha256"]):
            integrity = "missing"
        elif v["version"] in failed:
            integrity = "failed"
        else:
            integrity = "unchecked"
        masked = v.get("masked_regression") or {}
        if (v["version"], "regression") in arts:
            regression = "ready"
        elif masked.get("status") == "not_stored":
            regression = "not_stored"
        else:
            regression = "none"
        reason = masked.get("reason") if regression == "not_stored" else None
        out[v["version"]] = {
            "integrity": integrity,
            "regression": regression,
            "regression_reason": reason,
        }
    return out


def _row(v: dict, ta: dict, parent, deprecated: dict, state: dict) -> dict:
    dep = deprecated.get(v["version"])
    return {
        "version": v["version"],
        "parent_version": parent,
        "job_id": v["job_id"],
        "sha256": v["sha256"],
        "test_sha256": v["test_sha256"] or v.get("job_sha256_test"),
        "approved_by": v["approved_by"],
        "created_at": _iso(v["created_at"]),
        "current": v["version"] == ta["current_version"],
        "deprecated": {**dep, "at": _iso(dep["at"])} if dep else None,
        "integrity": state["integrity"],
        "regression": state["regression"],
        "regression_reason": state["regression_reason"],
        "changelog": v["changelog"],
    }


def _event(e: dict) -> dict:
    return {"id": e["id"], "at": _iso(e["at"]), "event": e["event"], "data": e["data"]}


def _semver(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split("."))


# --- reads ------------------------------------------------------------------------------------


@router.get("/addons")
def addons(
    _: Viewer,
    request: Request,
    store: StoreDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> dict:
    tas = store.tas()
    root = _settings(request).store_root
    out = [_item(store, t, root) for t in tas[offset : offset + limit]]
    return {"addons": out, "total": len(tas), "limit": limit, "offset": offset}


@router.get("/addons/migration")
def migration(_: AdminSession, store: StoreDep) -> dict:
    """The v1 package store migration's state (see orchestrator/store_migration.py)."""
    return store_migration.report(store.conn)


@router.get("/addons/{app}")  # after /addons/migration: a path match ignores the pattern
def addon(app: AppPath, _: Viewer, request: Request, store: StoreDep) -> dict:
    """One add-on as a list item (no page limit to fall outside of)."""
    return _item(store, _ta(store, app), _settings(request).store_root)


def _item(store: db.Store, t: dict, root) -> dict:
    versions = store.ta_versions(t["app"])
    states = _states(store, t["app"], versions, root)
    return {
        "app": t["app"],
        "sourcetype": t["sourcetype"],
        "vendor": t["vendor"],
        "product": t["product"],
        "current_version": t["current_version"],
        "latest_version": max((v["version"] for v in versions), key=_semver, default=None),
        "versions": [v["version"] for v in versions],
        "legacy_name": t["app"].startswith("TA-parsewright-"),
        "integrity": "attention"
        if any(s["integrity"] in ("failed", "missing") for s in states.values())
        else "ok",
        "deprecated_count": len(store.deprecations(t["app"])),
        "updated_at": _iso(t["updated_at"]),
    }


@router.get("/addons/{app}/versions")
def versions(app: AppPath, _: Viewer, request: Request, store: StoreDep) -> dict:
    ta = _ta(store, app)
    rows = store.ta_versions(app)
    parents, deprecated = _parents(store, app, rows), store.deprecations(app)
    states = _states(store, app, rows, _settings(request).store_root)
    return {
        "versions": [
            _row(v, ta, parents[v["version"]], deprecated, states[v["version"]])
            for v in reversed(rows)  # newest first
        ],
        "events": [_event(e) for e in store.ta_events(app)],
    }


@router.get("/addons/{app}/versions/{version}")
def version(app: AppPath, version: VersionPath, who: Viewer, request: Request, store: StoreDep):
    ta = _ta(store, app)
    v = _version(store, app, version)
    rows = store.ta_versions(app)
    parents = _parents(store, app, rows)
    state = _states(store, app, [v], _settings(request).store_root)[version]
    files = []
    if state["integrity"] != "missing":
        data = _read(request, store, who, app, version, "promoted")
        state["integrity"] = "ok"  # just read and verified
        try:
            files = file_list(data, app)
        except PackageRefused:
            raise HTTPException(409, "the stored package breaks the package rules") from None
    chain, at = [], parents.get(version)
    while at is not None and at not in chain and len(chain) < 1000:
        chain.append(at)
        at = parents.get(at)
    return {
        **_row(v, ta, parents[version], store.deprecations(app), state),
        "files": files,
        "packages": [
            {"kind": a["kind"], "sha256": a["sha256"], "size": a["size"]}
            for a in store.artifacts(app, version)
        ],
        "lineage": {
            "parents": chain,
            "children": [k for k, p in parents.items() if p == version],
        },
    }


@router.get("/addons/{app}/versions/{version}/files/{path:path}")
def file(
    app: AppPath,
    version: VersionPath,
    path: FilePath,
    who: Viewer,
    request: Request,
    store: StoreDep,
) -> dict:
    # Starlette's {path:path} match drops a trailing newline ("$" matches before it), so the
    # raw path is checked too: a control character anywhere is no listed file.
    if any(ord(c) < 32 or ord(c) == 127 for c in request.scope["path"]):
        raise HTTPException(404, "no such file in this version")
    _ta(store, app)
    _version(store, app, version)
    data = _read(request, store, who, app, version, "promoted")
    try:
        raw = read_file(data, app, path)  # exact match against the file list only
    except PackageRefused:
        raise HTTPException(404, "no such file in this version") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    kind = "conf" if path.endswith(".conf") else "csv" if path.endswith(".csv") else "text"
    out = {
        "path": path,
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "text": text,
        "binary": text is None,
        "kind": kind,
    }
    if kind == "csv" and text is not None:
        out["rows"] = list(csv.reader(io.StringIO(text)))[:5000]
    return out


def _filename(app: str, version: str, kind: str) -> str:
    return f"{app}-{version}{'-tested' if kind == 'tested' else ''}.tgz"


@router.get("/addons/{app}/versions/{version}/download")
def download(
    app: AppPath,
    version: VersionPath,
    who: Viewer,
    request: Request,
    store: StoreDep,
    package: Annotated[Literal["promoted", "tested"], Query()] = "promoted",
) -> Response:
    _ta(store, app)
    _version(store, app, version)
    data = _read(request, store, who, app, version, package)
    sha = record_download(store, who, request, app, version, package)
    name = _filename(app, version, package)  # app and version passed their patterns
    return Response(
        data,
        media_type="application/gzip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Parsemaxxing-SHA256": sha,
        },
    )


@router.get("/addons/{app}/versions/{version}/sha256sums")
def sha256sums(app: AppPath, version: VersionPath, _: Viewer, store: StoreDep) -> Response:
    _ta(store, app)
    _version(store, app, version)
    lines = [
        f"{a['sha256']}  {_filename(app, version, a['kind'])}\n"
        for a in store.artifacts(app, version)
        if a["kind"] in KINDS
    ]
    return Response("".join(lines), media_type="text/plain")


@router.get("/addons/{app}/compare")
def compare(
    app: AppPath,
    who: Viewer,
    request: Request,
    store: StoreDep,
    from_: Annotated[str, Query(alias="from", pattern=VERSION_RE, max_length=20)],
    to: VersionQuery,
    file: Annotated[str | None, Query(max_length=200)] = None,
) -> dict:
    from parsemaxxing.ta_store.diff import compare as diff

    _ta(store, app)
    _version(store, app, from_)
    _version(store, app, to)
    a, b = _files(request, store, who, app, from_), _files(request, store, who, app, to)
    if file is not None:
        if file not in a and file not in b:
            raise HTTPException(404, "no such file in either version")
        a = {k: v for k, v in a.items() if k == file}
        b = {k: v for k, v in b.items() if k == file}
    return {"from": from_, "to": to, **diff(a, b)}


# --- writes -----------------------------------------------------------------------------------


class Deprecation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason


@router.post("/addons/{app}/versions/{version}/deprecate")
def deprecate(
    app: AppPath,
    version: VersionPath,
    body: Deprecation,
    who: AdminSession,
    request: Request,
    store: StoreDep,
) -> dict:
    return _deprecation(app, version, body, who, request, store, "deprecated")


@router.post("/addons/{app}/versions/{version}/undeprecate")
def undeprecate(
    app: AppPath,
    version: VersionPath,
    body: Deprecation,
    who: AdminSession,
    request: Request,
    store: StoreDep,
) -> dict:
    return _deprecation(app, version, body, who, request, store, "undeprecated")


def _deprecation(app, version, body, who, request, store, event: str) -> dict:
    with _audited(request, store, who, f"ta_{event[:-1]}", app=app, version=version):
        _ta(store, app)
        _version(store, app, version)
        with store.ta_lock(app):
            now = store.deprecation(app, version) is not None
            if now == (event == "deprecated"):  # a replay: nothing to record
                return {"app": app, "version": version, "deprecated": now, "changed": False}
            store.ta_event(
                app, event, {"version": version, "reason": body.reason, "by": who.username}
            )
    return {"app": app, "version": version, "deprecated": not now, "changed": True}


class Revert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    confirm: str | None = Field(None, max_length=20)


@router.post("/addons/{app}/versions/{version}/revert")
def revert(
    app: AppPath, version: VersionPath, body: Revert, who: Admin, request: Request, store: StoreDep
) -> dict:
    return revert_lab(request, store, who, app, version, body.environment, body.confirm)


def revert_lab(
    request: Request,
    store: db.Store,
    who,
    app: str,
    version: str,
    environment: str,
    confirm: str | None,
    event: str = "ta_revert",
) -> dict:
    """Install a stored version on the sandbox (also `POST /tas/{app}/rollback`)."""
    settings = _settings(request)

    def outcome(result: str, **detail) -> None:
        audit.record(
            store.conn,
            event,
            result,
            who.username,
            who.user_id,
            client_ip(request),
            app=app,
            version=version,
            environment=environment,
            **detail,
        )

    try:
        ta = _ta(store, app)
        _version(store, app, version)
    except HTTPException:
        outcome("failure", reason="not found")
        raise
    # shortcut: sandbox-only revert; production environments get it with Phase 18's pipeline
    if environment != "lab":
        outcome("failure", reason="environment")
        raise HTTPException(409, PHASE_18)
    try:
        message = promote.rollback(
            store,
            settings.runs_dir,
            app,
            version,
            SplunkClient(settings),
            settings.packages_dir,
            out=lambda line, *_: log.info("revert %s: %s", app, line),
            store_root=settings.store_root,
            confirm=confirm,
            by=who.username,
            who=who,
            ip=client_ip(request),
        )
    except promote.IntegrityFailed:
        outcome("failure", reason="integrity failed")
        raise HTTPException(409, "integrity failed") from None
    except promote.TransitionRefused as e:  # its messages are written for the operator
        outcome("failure", reason=type(e).__name__)
        raise HTTPException(409, str(e)) from None
    except (SplunkError, ValueError, RuntimeError) as e:  # these can name paths: log only
        outcome("failure", reason=type(e).__name__)
        log.warning("revert refused: %s", type(e).__name__)
        status = 502 if isinstance(e, SplunkError) else 409
        raise HTTPException(status, "rollback refused; see the engine log") from None
    outcome("success")
    return {
        "app": app,
        "version": version,
        "result": message,
        "current_version": version,
        "previous_version": ta["current_version"],
    }
