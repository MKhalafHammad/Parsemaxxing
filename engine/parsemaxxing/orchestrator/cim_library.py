"""The CIM library and each environment's CIM state (design 7.16, Phase 17c; migration 013).

- `upload`: an admin's Splunk_SA_CIM package, read by `cim_spec.library.read_package` (safe tar,
  in memory, nothing run), its bytes into the write-once package store, its normalized models
  into the insert-only `cim_models`. A version is uploaded once: the same bytes again change
  nothing, other bytes for a stored version are refused.
- `catalog_for`: the definitions for exactly one x.y.z version; an environment that chose its
  own (modified) definitions gets them for the models it changed.
- `check_local_changes`: read the installed version and the data model definitions from an
  environment (read account) and keep them; `env_status` compares them with the package per
  model. A definition that cannot be read is "unknown", never "same" (pending Q21).
- `install_on_sandbox`: the library package's stored bytes onto a sandbox (deploy token,
  sandbox only, no run active there). The API audits it.
- `run_context`: what a job's CIM stage uses on its sandbox (the catalog, or the block message,
  or the bundled fallback with its warning; the spec key table; the minimum fit).
"""

import os
import uuid
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from parsemaxxing.cim_spec.catalog import Catalog, bundled
from parsemaxxing.cim_spec.library import (
    CimPackageRefused,
    compare,
    model_from_dict,
    model_to_dict,
    normalize_model,
    read_package,
)
from parsemaxxing.environments import store as es
from parsemaxxing.environments.versions import cim_unaccepted
from parsemaxxing.ledger import store as db
from parsemaxxing.orchestrator import specs
from parsemaxxing.settings import CimSettings, Scope, SettingsService
from parsemaxxing.ta_store import PackageStore
from parsemaxxing.ta_store.store import IntegrityError

APP = "Splunk_SA_CIM"


class VersionConflict(Exception):
    """A different package is already stored for this version (uploads are never replaced)."""

    def __init__(self, version: str, sha256: str):
        super().__init__(
            f"Splunk_SA_CIM {version} is already in the library with a different SHA-256 "
            f"({sha256[:12]}…)"
        )
        self.version, self.sha256 = version, sha256


def blocked_message(version: str, environment: str) -> str:
    return f"Upload Splunk_SA_CIM {version}, the version installed in {environment}"


# --- library ---------------------------------------------------------------------------------


def package_row(conn: psycopg.Connection, version: str) -> dict | None:
    return conn.execute(
        "SELECT version, sha256, size, uploaded_by, uploaded_at, models FROM cim_packages"
        " WHERE version = %s",
        (version,),
    ).fetchone()


def packages(conn: psycopg.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT version, sha256, size, uploaded_by, uploaded_at, models FROM cim_packages"
    ).fetchall()
    return sorted(rows, key=lambda r: tuple(int(x) for x in r["version"].split(".")), reverse=True)


def upload(conn: psycopg.Connection, store: PackageStore, data: bytes, by: str) -> dict:
    """Store a package once. {"version", "sha256", "models", "size", "created"}; raises
    CimPackageRefused (nothing stored) or VersionConflict."""
    pkg = read_package(data)  # every refusal happens before anything is stored
    existing = package_row(conn, pkg.version)
    if existing is not None:
        if existing["sha256"] != pkg.sha256:
            raise VersionConflict(pkg.version, existing["sha256"])
        return {**package_summary(existing), "created": False}
    try:
        store.put(data)
    except ValueError as e:  # larger than the store accepts
        raise CimPackageRefused(str(e)) from None
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO cim_packages (version, sha256, size, uploaded_by, models)"
                " VALUES (%s, %s, %s, %s, %s)",
                (pkg.version, pkg.sha256, len(data), by, len(pkg.models)),
            )
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO cim_models (version, model, sha256, definition)"
                    " VALUES (%s, %s, %s, %s)",
                    [
                        (pkg.version, name, m.sha256, Jsonb(model_to_dict(m)))
                        for name, m in sorted(pkg.models.items())
                    ],
                )
    except psycopg.errors.UniqueViolation:  # a concurrent upload of the same version won
        row = package_row(conn, pkg.version)
        if row is None or row["sha256"] != pkg.sha256:
            raise VersionConflict(pkg.version, row["sha256"] if row else "") from None
        return {**package_summary(row), "created": False}
    return {**package_summary(package_row(conn, pkg.version)), "created": True}


def package_summary(row: dict) -> dict:
    return {
        "version": row["version"],
        "sha256": row["sha256"],
        "size": row["size"],
        "models": row["models"],
        "uploaded_by": row["uploaded_by"],
        "uploaded_at": row["uploaded_at"].isoformat() if row.get("uploaded_at") else None,
    }


def models(conn: psycopg.Connection, version: str) -> dict[str, dict]:
    """{model: {"sha256", "definition"}} of one library version."""
    return {
        r["model"]: r
        for r in conn.execute(
            "SELECT model, sha256, definition FROM cim_models WHERE version = %s ORDER BY model",
            (version,),
        ).fetchall()
    }


def catalog_for(
    conn: psycopg.Connection, version: str | None, environment: str | None = None
) -> Catalog | None:
    """The library's definitions for exactly this version, or None. With an environment that
    chose its own definitions, its modified models replace the package's (source "modified")."""
    if not version or cim_unaccepted(version):
        return None
    rows = models(conn, version)
    if not rows:
        return None
    defs = {name: model_from_dict(r["definition"]) for name, r in rows.items()}
    source = "library"
    if environment:
        state = env_row(conn, environment)
        if state and state["use_modified"] and state["installed_version"] == version:
            for r in env_models(conn, environment):
                if r["definition"] is not None and r["model"] in defs:
                    if r["sha256"] != defs[r["model"]].sha256:
                        defs[r["model"]] = model_from_dict(r["definition"])
                        source = "modified"
    return Catalog(defs, version, source)


# --- environments ----------------------------------------------------------------------------


def env_row(conn: psycopg.Connection, environment: str) -> dict | None:
    return conn.execute("SELECT * FROM env_cim WHERE environment = %s", (environment,)).fetchone()


def env_models(conn: psycopg.Connection, environment: str) -> list[dict]:
    return conn.execute(
        "SELECT model, sha256, definition, read_at FROM env_cim_models WHERE environment = %s"
        " ORDER BY model",
        (environment,),
    ).fetchall()


def installed_version(conn: psycopg.Connection, environment: dict) -> tuple[str | None, str | None]:
    """(version, source): the last read or entered one, else the environment's own column."""
    row = env_row(conn, environment["id"])
    if row is not None:
        return row["installed_version"], row["source"]
    return environment["cim_version"], ("admin" if environment["cim_version"] else None)


def _save_version(
    conn: psycopg.Connection,
    eid: str,
    version: str | None,
    source: str,
    by: str,
    read_error: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO env_cim (environment, installed_version, read_at, source, read_error,"
        " updated_by) VALUES (%(e)s, %(v)s, CASE WHEN %(rest)s THEN now() END, %(s)s, %(err)s,"
        " %(by)s) ON CONFLICT (environment) DO UPDATE SET installed_version ="
        " EXCLUDED.installed_version, read_at = EXCLUDED.read_at, source = EXCLUDED.source,"
        " read_error = EXCLUDED.read_error, updated_by = EXCLUDED.updated_by, updated_at = now()",
        {
            "e": eid,
            "v": version,
            "rest": source == "rest",
            "s": source,
            "err": read_error,
            "by": by[:200],
        },
    )
    if version is not None:  # the environment list shows it too (UI C1 fallback)
        conn.execute(
            "UPDATE environments SET cim_version = %s, version = version + 1, updated_at = now(),"
            " updated_by = %s WHERE id = %s AND cim_version IS DISTINCT FROM %s",
            (version, by[:200], eid, version),
        )


def set_installed(conn: psycopg.Connection, eid: str, version: str, by: str) -> None:
    """An admin states the installed version (handoff-only environments, or a failed read)."""
    if problem := cim_unaccepted(version):
        raise es.Refused(422, problem)
    with conn.transaction():
        _save_version(conn, eid, version, "admin", by)
        conn.execute("DELETE FROM env_cim_models WHERE environment = %s", (eid,))


def set_use_modified(conn: psycopg.Connection, eid: str, use: bool, by: str) -> None:
    cur = conn.execute(
        "UPDATE env_cim SET use_modified = %s, updated_by = %s, updated_at = now()"
        " WHERE environment = %s",
        (use, by[:200], eid),
    )
    if cur.rowcount != 1:
        raise es.Refused(409, "Refresh the CIM version of this environment first.")


def check_local_changes(conn: psycopg.Connection, eid: str, client, by: str) -> dict:
    """Read the installed version and every data model definition (read account) and keep
    them. {"installed_version", "models", "read_error"}; a failed read is recorded, not raised."""
    try:
        version = client.installed_cim_version()
    except Exception as e:  # noqa: BLE001 - the reason is kept for the tab, never server text
        _save_version(conn, eid, None, "rest", by, f"the CIM version could not be read ({_why(e)})")
        return {"installed_version": None, "models": 0, "read_error": "version"}
    raw: dict | None = {}
    error = None
    if version is not None:
        try:
            raw = client.datamodels()
        except Exception as e:  # noqa: BLE001
            error = f"the data models could not be read ({_why(e)})"
            raw = None
    if raw is None and version is not None:
        # No answer is not "no models" (Q21): every package model is recorded as unreadable,
        # so none counts as the same or as missing from the environment.
        raw = {name: None for name in models(conn, version)}
        error = error or "the data models could not be listed"
    with conn.transaction():
        _save_version(conn, eid, version, "rest", by, error)
        conn.execute("DELETE FROM env_cim_models WHERE environment = %s", (eid,))
        rows = []
        for name, definition in sorted(raw.items())[:500]:
            model = None
            if isinstance(definition, dict):
                try:
                    model = normalize_model(definition)
                except CimPackageRefused:
                    model = None
            if model is not None and model.name != name:
                model = None  # a definition must describe the model it is listed as
            rows.append(
                (
                    eid,
                    name,
                    model.sha256 if model else None,
                    Jsonb(model_to_dict(model)) if model else None,
                )
            )
        if rows:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO env_cim_models (environment, model, sha256, definition)"
                    " VALUES (%s, %s, %s, %s)",
                    rows,
                )
    return {"installed_version": version, "models": len(raw), "read_error": error}


def _why(e: Exception) -> str:
    status = getattr(e, "status", None)
    return f"HTTP {status}" if isinstance(status, int) else type(e).__name__


def local_changes(conn: psycopg.Connection, eid: str, version: str) -> list[dict]:
    """Per model: result same / modified / env_only / package_only / unknown, and for modified
    the readable differences (package -> environment)."""
    pkg = models(conn, version)
    env = {r["model"]: r for r in env_models(conn, eid)}
    out = []
    for name in sorted(set(pkg) | set(env)):
        p, e = pkg.get(name), env.get(name)
        entry: dict = {"model": name, "differences": []}
        if e is None:
            entry["result"] = "package_only"
        elif e["sha256"] is None:
            entry["result"] = "unknown"  # pending Q21: never treated as the same
        elif p is None:
            entry["result"] = "env_only"
        elif p["sha256"] == e["sha256"]:
            entry["result"] = "same"
        else:
            entry["result"] = "modified"
            entry["differences"] = compare(
                model_from_dict(p["definition"]), model_from_dict(e["definition"])
            )[:500]
        entry["package_sha256"] = p["sha256"] if p else None
        entry["environment_sha256"] = e["sha256"] if e else None
        out.append(entry)
    return out


def env_status(conn: psycopg.Connection, environ: dict, eid: str) -> dict:
    """Everything the "CIM and versions" tab shows for one environment (its own values only)."""
    env = es.environment(conn, eid)
    version, source = installed_version(conn, env)
    row = env_row(conn, eid)
    required = SettingsService(conn, environ).get(CimSettings, Scope(eid)).library_required
    lib = package_row(conn, version) if version else None
    if version is None:
        if row and row["source"] == "rest" and row["read_at"] and not row["read_error"]:
            status = "not_installed"
        else:
            status = "unknown"
    else:
        status = "match" if lib else "blocked"
    out: dict = {
        "environment": eid,
        "kind": env["kind"],
        "connected": env["connected"],
        "installed_version": version,
        "source": source,
        "read_at": _iso(row["read_at"]) if row else None,
        "read_error": row["read_error"] if row else None,
        "updated_by": row["updated_by"] if row else None,
        "updated_at": _iso(row["updated_at"]) if row else None,
        "status": status,
        "block_reason": blocked_message(version, eid) if status == "blocked" else None,
        "library_required": required,
        "fallback": (
            {"catalog": "bundled", "models": len(bundled().models())}
            if status == "blocked" and not required
            else None
        ),
        "library": package_summary(lib) if lib else None,
        "use_modified": bool(row and row["use_modified"]),
    }
    changes = local_changes(conn, eid, version) if lib else []
    if not env["connected"]:
        reason = "no_connection"
    elif not lib:
        reason = "no_library_package"
    elif row is None or row["source"] != "rest":
        reason = "not_read"
    else:
        reason = None
    counts = {k: 0 for k in ("same", "modified", "env_only", "package_only", "unknown")}
    for c in changes:
        counts[c["result"]] += 1
    out["local_changes"] = {
        "checked": reason is None,
        "reason": reason,
        "read_at": _iso(row["read_at"]) if row else None,
        "counts": counts,
        "models": changes if reason is None else [],
    }
    if env["kind"] == "production" and env["sandbox_id"]:
        sv, _ = installed_version(conn, es.environment(conn, env["sandbox_id"]))
        out["sandbox"] = {"id": env["sandbox_id"], "cim_version": sv, "same": sv == version}
    else:
        out["linked"] = [
            {
                "id": r["id"],
                "name": r["name"],
                "cim_version": (v := installed_version(conn, es.environment(conn, r["id"]))[0]),
                "same": v == version,
            }
            for r in es.linked(conn, eid)
        ]
    out["splunk_versions"] = splunk_versions(conn, env)
    return out


def splunk_versions(conn: psycopg.Connection, env: dict) -> list[dict]:
    """One row per Splunk version among this environment's nodes, with its spec bundle."""
    by_version: dict[str, list[str]] = {}
    for n in es.nodes(conn, env["id"]):
        if n["splunk_version"]:
            by_version.setdefault(n["splunk_version"], []).append(n["host"])
    if not by_version and env["splunk_version"]:
        by_version[env["splunk_version"]] = []
    return [
        {"version": v, "nodes": sorted(hosts), "spec_bundle": specs.bundle_summary(conn, v)}
        for v, hosts in sorted(by_version.items())
    ]


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def job_catalog(conn: psycopg.Connection, job: str) -> Catalog | None:
    """The library definitions a job's CIM stage used (jobs.cim_version and its catalog source),
    so promotion and revert gate the same tags; None for jobs judged with the bundled catalog."""
    row = conn.execute(
        "SELECT cim_version, sandbox_id,"
        " record #>> '{report,decisions,cim_selection,catalog,source}' AS source"
        " FROM jobs WHERE id = %s",
        (job,),
    ).fetchone()
    if row is None or not row["cim_version"]:
        return None
    env = row["sandbox_id"] if row["source"] == "modified" else None
    return catalog_for(conn, row["cim_version"], env)


# --- sandbox install -------------------------------------------------------------------------


def active_run(conn: psycopg.Connection, sandbox: str) -> str | None:
    row = conn.execute(
        "SELECT id FROM jobs WHERE sandbox_id = %s AND status = ANY(%s) ORDER BY id LIMIT 1",
        (sandbox, list(db.WORKING)),
    ).fetchone()
    return row["id"] if row else None


def install_on_sandbox(
    conn: psycopg.Connection,
    store: PackageStore,
    eid: str,
    client,
    version: str,
    by: str,
    packages_dir: Path,
) -> dict:
    """Install the library's stored bytes for `version` on the sandbox `eid`. Refused (es.Refused)
    for a production environment, an unknown version or a run active on the sandbox."""
    env = es.environment(conn, eid)
    if env["kind"] != "sandbox":
        raise es.Refused(409, "CIM is installed only on sandboxes from here.")
    row = package_row(conn, version)
    if row is None:
        raise es.Refused(409, f"Upload Splunk_SA_CIM {version} first.")
    if job := active_run(conn, eid):
        raise es.Refused(409, f"{eid} is running run {job}. Install when it finishes.")
    try:
        data = store.get(row["sha256"])  # IntegrityError / MissingPackage: the caller says so
    except OSError:  # a link in place of the stored file (ELOOP)
        raise IntegrityError(row["sha256"]) from None
    path = packages_dir / f"cim-{uuid.uuid4().hex}.tgz"
    with db.Store(conn).advisory(db.SPLUNK_WRITE_LOCK):  # one Splunk write at a time
        if job := active_run(conn, eid):  # claimed while this request waited for the lock
            raise es.Refused(409, f"{eid} is running run {job}. Install when it finishes.")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            installed = client.install_cim(path, row["sha256"])
        finally:
            path.unlink(missing_ok=True)
    # design 7.16: the install is recorded in the ledger (the API adds the audit row)
    db.Store(conn).platform_event(
        "cim_installed",
        {"environment": eid, "version": installed, "sha256": row["sha256"], "by": by[:200]},
    )
    result = check_local_changes(conn, eid, client, by)
    if result["installed_version"] is None:  # the read failed; the install itself answered
        _save_version(conn, eid, installed, "rest", by, "installed; refresh to read data models")
    return {"installed_version": installed, "sha256": row["sha256"], **result}


# --- a job's CIM context -----------------------------------------------------------------------


@dataclass
class CimContext:
    """What a job's CIM stage uses. catalog None: CIM work is blocked (`blocked` says why)."""

    catalog: Catalog | None
    blocked: str | None = None
    warning: str | None = None
    min_fit: float = 0.5
    key_table: object | None = None  # guardrails.spec_keys.KeyTable
    splunk_version: str | None = None

    def definitions(self, used: list[str] | None = None) -> dict[str, str]:
        if self.catalog is None:
            return {}
        names = used if used is not None else self.catalog.models()
        return {m: self.catalog.definition_hash(m) for m in names if m in self.catalog.models()}


def run_context(conn: psycopg.Connection, environ: dict, sandbox: str, client=None) -> CimContext:
    """The sandbox's installed version is read live at run start (appsec P17c-L5): a version
    that changed since the stored read blocks the CIM stage (parsing still runs) and replaces
    the stored read, whose data model definitions are then stale and dropped."""
    env = es.environment(conn, sandbox)
    stored, _ = installed_version(conn, env)
    version, changed = stored, False
    if client is not None and hasattr(client, "installed_cim_version"):
        try:
            live = client.installed_cim_version()
        except Exception:  # noqa: BLE001 - unreadable now: the stored read stands
            live = stored
        if live != stored:
            with conn.transaction():
                _save_version(conn, sandbox, live, "rest", "worker")
                conn.execute("DELETE FROM env_cim_models WHERE environment = %s", (sandbox,))
            changed, version = stored is not None, live
    cfg = SettingsService(conn, environ).get(CimSettings, Scope(sandbox))
    splunk_v = env["splunk_version"] or specs.sandbox_version(conn)
    table = specs.key_table(conn, splunk_v) if splunk_v else None
    ctx = CimContext(None, min_fit=cfg.min_fit, key_table=table, splunk_version=splunk_v)
    if changed:
        ctx.blocked = (
            f"Splunk_SA_CIM on {sandbox} changed from {stored} to {version or 'not installed'} "
            f"since it was last read; check its CIM tab, then run again"
        )
        return ctx
    ctx.catalog = catalog_for(conn, version, sandbox)
    if ctx.catalog is not None:
        return ctx
    why = (
        blocked_message(version, sandbox)
        if version
        else f"The Splunk_SA_CIM version of {sandbox} is unknown; refresh it on its CIM tab"
    )
    if cfg.library_required:
        ctx.blocked = why
    else:
        ctx.catalog = bundled()
        ctx.warning = f"{why}. Until then this run uses the bundled test catalog."
    return ctx
