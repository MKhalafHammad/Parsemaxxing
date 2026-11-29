"""App shell API (design 7.13, 7.7 A02 and A08): the first-run checklist, Security health,
About, "Needs you" and global search. Mounted by api/app.py.

Durable state lives in `auth_events` (append-only, hash-chained), so nothing here needs its
own table: a connection test passes the checklist while its recorded settings fingerprint
still matches; the KEK backup acknowledgement names the KEK fingerprint it was given for (a
rotated KEK re-opens the item); an integrity check records its result and time.
"""

import os
import stat
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

import parsemaxxing
from parsemaxxing import config
from parsemaxxing.api.settings_api import fingerprint
from parsemaxxing.auth import events
from parsemaxxing.auth.model import Principal, Role
from parsemaxxing.auth.policy import Admin, AdminSession, StoreDep, Viewer, client_ip
from parsemaxxing.auth.service import admin_exists
from parsemaxxing.ledger import backup
from parsemaxxing.ledger import store as db
from parsemaxxing.orchestrator import providers
from parsemaxxing.secrets import VaultError
from parsemaxxing.settings import (
    PLATFORM,
    AuthSettings,
    LdapSettings,
    LlmSettings,
    Scope,
    SettingsError,
    SettingsService,
    SplunkSettings,
)

router = APIRouter()
FAILED = ("stage_failed", "error", "smoke_failed", "promotion_failed")
TOKEN_WARN_DAYS = 14  # "Needs you" (screens-settings: warning at 14 and 3 days)
HEALTH_TOKEN_DAYS = 7
BACKUP_WARN_DAYS = 7
SEARCH_CAP = 50
# .env.example placeholders: a secret variable still holding one is a misconfiguration.
PLACEHOLDER_VARS = ("LLM_API_KEY", "SPLUNK_SEARCH_TOKEN", "SPLUNK_DEPLOY_TOKEN")


def _last(store: db.Store, event: str, kind: str | None = None) -> dict | None:
    return store.conn.execute(
        "SELECT id, at, outcome, detail FROM auth_events WHERE event = %s"
        " AND (%s::text IS NULL OR detail->>'kind' = %s) ORDER BY id DESC LIMIT 1",
        (event, kind, kind),
    ).fetchone()


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _kek_id(request: Request) -> str | None:
    try:
        return request.app.state.kek().id
    except (VaultError, OSError):
        return None


def _admins_without_mfa(store: db.Store) -> list[str]:
    rows = store.conn.execute(
        "SELECT u.username FROM users u LEFT JOIN user_mfa m ON m.user_id = u.id"
        " WHERE u.role = 'admin' AND u.disabled_at IS NULL AND m.confirmed_at IS NULL"
        " ORDER BY u.username"
    ).fetchall()
    return [r["username"] for r in rows]


# shortcut: per engine process (several workers multiply the limit); move to the database if
# one process can no longer be assumed to see a user's requests.
RATE_LIMITS = {"search": (30, 60.0), "verify": (3, 60.0)}  # kind -> (requests, per seconds)
_hits: dict[tuple[str, str], list[float]] = {}
_hits_lock = threading.Lock()


def rate_limit(kind: str, user_id: str) -> None:
    """Per user: at most RATE_LIMITS[kind] requests per window, else 429 with Retry-After."""
    limit, window = RATE_LIMITS[kind]
    now = time.monotonic()
    with _hits_lock:
        hits = [t for t in _hits.get((kind, user_id), []) if now - t < window]
        if len(hits) >= limit:
            _hits[(kind, user_id)] = hits
            wait = int(window - (now - hits[0])) + 1
            raise HTTPException(
                429, "Too many requests. Try again shortly.", {"Retry-After": str(wait)}
            )
        _hits[(kind, user_id)] = [*hits, now]


# --- first-run checklist ---------------------------------------------------------------------


def _item(id_: str, done: bool, reason: str = "", blocked: bool = False, **extra) -> dict:
    return {
        "id": id_,
        "done": done,
        "blocked": blocked and not done,
        "optional": False,
        "planned": False,
        "unknown": False,  # the settings behind it cannot be read (invalid stored or env value)
        "reason": "" if done else reason,
    } | extra


def _tested(request: Request, store: db.Store, kind: str, configured: bool) -> dict:
    last = _last(store, "settings_test", kind)
    if not configured:
        return _item(f"{kind}_tested", False, "Configure it first.", blocked=True)
    if last is None:
        return _item(f"{kind}_tested", False, "Not tested yet.")
    if last["detail"].get("config") != fingerprint(request, store, kind):
        return _item(f"{kind}_tested", False, "The settings changed since the last test.")
    passed = last["outcome"] == "success"
    return _item(f"{kind}_tested", passed, "The last test failed.", last_test_at=_iso(last["at"]))


def _connection_items(
    request: Request, store: db.Store, kind: str, cls, scope: Scope, fields: tuple, reason: str
) -> list[dict]:
    svc = SettingsService(store.conn, request.app.state.environ)
    try:
        explained = svc.explain(cls, scope)
        ok = all(explained[f].value for f in fields)
        return [_item(f"{kind}_configured", ok, reason), _tested(request, store, kind, ok)]
    except SettingsError as e:  # names fields, never values
        bad = f"The {kind} settings cannot be read: {e}"
        return [_item(f"{kind}_{x}", False, bad, unknown=True) for x in ("configured", "tested")]


def _data_policy(request: Request, store: db.Store) -> dict:
    """Todo while hosted models are forbidden and a built agent's provider is hosted: no run
    could start (design 7.6). Done otherwise."""
    try:
        forbidding = providers.forbidding_scopes(store.conn, request.app.state.environ)
        hosted = providers.hosted_in_use(store.conn, request.app.state.settings)
    except SettingsError as e:  # names fields, never values
        return _item("data_policy", False, f"The data policy cannot be read: {e}", unknown=True)
    if not (forbidding and hosted):
        return _item("data_policy", True)
    agent, provider = hosted[0]
    return _item(
        "data_policy",
        False,
        f"Agent {agent} uses the hosted provider {provider}, and hosted models are not allowed by"
        f" {providers.scope_label(forbidding[0])}. Allow them in Settings → Data policies, or"
        " assign an on-prem provider.",
    )


def setup_status(request: Request, store: db.Store) -> dict:
    no_mfa = _admins_without_mfa(store)
    kek_id = _kek_id(request)
    ack = store.conn.execute(
        "SELECT at FROM auth_events WHERE event = 'kek_backup_acknowledged'"
        " AND detail->>'kek_id' = %s ORDER BY id DESC LIMIT 1",
        (kek_id or "",),
    ).fetchone()
    items = [
        _item("admin_created", admin_exists(store.conn), "No admin account yet."),
        _item(
            "admin_mfa",
            admin_exists(store.conn) and not no_mfa,
            f"{len(no_mfa)} admin(s) without MFA.",
            admins_without_mfa=len(no_mfa),
        ),
        *_connection_items(
            request,
            store,
            "llm",
            LlmSettings,
            PLATFORM,
            ("base_url", "model", "api_key"),
            "Set the LLM base URL, model and API key.",
        ),
        _data_policy(request, store),
        *_connection_items(
            request,
            store,
            "splunk",
            SplunkSettings,
            Scope(config.V1_ENVIRONMENT),
            ("host", "search_token", "deploy_token"),
            "Set the sandbox Splunk host and both tokens.",
        ),
        _item(
            "kek_backup_acknowledged",
            ack is not None,
            "The engine cannot read its KEK." if kek_id is None else "Back up the KEK file.",
            blocked=kek_id is None,
            acknowledged_at=_iso(ack["at"]) if ack else None,
        ),
        _item("production_environment", False, "Planned (Phase 17).")
        | {
            "optional": True,
            "planned": True,
        },
    ]
    return {"complete": all(i["done"] for i in items if not i["optional"]), "items": items}


@router.get("/setup/status")
def get_setup_status(_: Viewer, request: Request, store: StoreDep) -> dict:
    return setup_status(request, store)


@router.post("/setup/kek-backup-acknowledged")
def kek_backup_acknowledged(who: AdminSession, request: Request, store: StoreDep) -> dict:
    """Idempotent for one KEK: a replay records nothing new."""
    kek_id = _kek_id(request)
    if kek_id is None:
        raise HTTPException(503, "The engine cannot read its KEK file.")
    seen = store.conn.execute(
        "SELECT 1 FROM auth_events WHERE event = 'kek_backup_acknowledged'"
        " AND detail->>'kek_id' = %s LIMIT 1",
        (kek_id,),
    ).fetchone()
    if seen is None:
        events.record(
            store.conn,
            "kek_backup_acknowledged",
            "success",
            who.username,
            who.user_id,
            client_ip(request),
            kek_id=kek_id,  # the public HMAC fingerprint, never key material
        )
    return setup_status(request, store)


# --- Security health -------------------------------------------------------------------------


def _check(id_: str, status: str, detail: str, fix: str = "", **extra) -> dict:
    return {"id": id_, "status": status, "detail": detail, "fix": fix} | extra


def _kek_file(request: Request) -> dict:
    path: Path = request.app.state.kek_path
    try:
        st = os.lstat(path)
    except OSError:
        return _check(
            "kek_file", "fail", "The KEK file is missing.", "Run `make secrets`, then restart."
        )
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return _check("kek_file", "fail", "The KEK file is not a regular file.", "Recreate it.")
    if st.st_mode & 0o077:
        return _check(
            "kek_file", "fail", "Group or others can read the KEK file.", "chmod 0400 it."
        )
    return _check("kek_file", "ok", "Owner-only regular file.")


def _vault_kek(request: Request, store: db.Store) -> dict:
    kek_id = _kek_id(request)
    if kek_id is None:
        return _check("vault_kek", "fail", "The engine cannot read its KEK.", "Check the file.")
    row = store.conn.execute("SELECT kek_id FROM vault_kek").fetchone()
    if row is None:
        return _check("vault_kek", "ok", "The vault is empty; it adopts this KEK on first use.")
    if row["kek_id"] != kek_id:
        return _check(
            "vault_kek",
            "fail",
            "This KEK is not the vault's KEK.",
            "Mount the KEK the vault was created with (or finish a rotation).",
        )
    return _check("vault_kek", "ok", "The KEK matches the vault's fingerprint.")


def _chains(store: db.Store) -> list[dict]:
    last = _last(store, "integrity_verify")
    out = []
    for name, label in (("ledger", "Ledger"), ("auth_events", "Audit log")):
        if last is None or name not in last["detail"]:
            out.append(_check(f"{name}_chain", "unknown", f"{label}: not verified yet."))
            continue
        r = last["detail"][name]
        bad = r.get("problems", 0)
        out.append(
            _check(
                f"{name}_chain",
                "fail" if bad else "ok",
                f"{label}: {bad} problem(s) in {r.get('rows', 0)} rows."
                if bad
                else f"{label}: {r.get('rows', 0)} rows verified.",
                "Restore from a backup and investigate (docs/setup.md)." if bad else "",
                checked_at=_iso(last["at"]),
            )
        )
    return out


def _backup_time(name: str) -> float | None:
    try:
        return datetime.strptime(name[4:20], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:  # pmx-20261399T... matches the name pattern but is no date
        return None


def _backup_age(request: Request) -> dict:
    folder: Path = request.app.state.backups_dir
    try:
        # the time in the name (pmx-<UTC>.dump.age): a copy or restore keeps it, unlike mtime
        times = [
            t
            for p in folder.iterdir()
            if backup.NAME.fullmatch(p.name) and p.is_file() and not p.is_symlink()
            if (t := _backup_time(p.name)) is not None
        ]
    except OSError:
        return _check(
            "backup_age",
            "unknown",
            "The backups folder is not visible to the engine.",
            "Mount it (PARSEMAXXING_BACKUPS_DIR) to see the newest backup here.",
        )
    if not times:
        return _check("backup_age", "warn", "No backup found.", "Run `make backup`.")
    days = (time.time() - max(times)) / 86400
    return _check(
        "backup_age",
        "warn" if days > BACKUP_WARN_DAYS else "ok",
        f"Newest backup is {days:.1f} days old.",
        "Run `make backup`." if days > BACKUP_WARN_DAYS else "",
        days=round(days, 1),
    )


def _ldap(svc: SettingsService) -> dict:
    s = svc.get(LdapSettings, PLATFORM)
    if not s.enabled:
        return _check("ldap_tls", "ok", "LDAP sign-in is off.")
    modes = sorted({"ldaps" if srv.ldaps else "starttls" for srv in s.servers})
    return _check(
        "ldap_tls",
        "ok" if s.ca_bundle else "fail",
        f"{', '.join(modes)}; the uploaded CA bundle only; host names checked."
        if s.ca_bundle
        else "No CA bundle uploaded.",
        "" if s.ca_bundle else "Upload the CA bundle under Authentication and LDAP.",
        modes=modes,
    )


def _placeholders(request: Request, svc: SettingsService) -> dict:
    env = request.app.state.environ
    found = [
        v
        for v in PLACEHOLDER_VARS
        if (val := env.get(v, "")).startswith(("your-", "changeme")) and val.endswith("-here")
    ]
    host = svc.get(SplunkSettings, Scope(config.V1_ENVIRONMENT)).host or ""
    if host == "splunk.example.com":
        found.append("splunk.host")
    if found:
        return _check(
            "placeholders",
            "fail",
            f"Placeholder values in use: {', '.join(found)}.",
            "Set real values in Settings (or remove them from .env).",
            names=found,
        )
    return _check("placeholders", "ok", "No placeholder values found.")


def _safe(id_: str, check: Callable[[], dict]) -> dict:
    try:
        return check()
    except SettingsError as e:  # names fields, never values
        return _check(id_, "unknown", f"The settings cannot be read: {e}", "Fix the setting.")


def _mfa_policy(svc: SettingsService) -> dict:
    on = svc.get(AuthSettings, PLATFORM).require_mfa_admins
    return _check(
        "require_mfa_admins",
        "ok" if on else "warn",
        "MFA is required for admins." if on else "MFA is optional.",
        "" if on else "Turn on Require MFA for admins.",
    )


def security_health(request: Request, store: db.Store) -> dict:
    svc = SettingsService(store.conn, request.app.state.environ)
    no_mfa = _admins_without_mfa(store)
    local_admins = store.conn.execute(
        "SELECT count(*) AS n FROM users WHERE role = 'admin' AND source = 'local'"
        " AND disabled_at IS NULL"
    ).fetchone()["n"]
    expiring = store.conn.execute(
        "SELECT count(*) AS n FROM api_tokens WHERE revoked_at IS NULL AND expires_at > now()"
        " AND expires_at < now() + make_interval(days => %s)",
        (HEALTH_TOKEN_DAYS,),
    ).fetchone()["n"]
    debug = request.app.state.environ.get("PARSEMAXXING_LOG_LEVEL", "").upper() == "DEBUG"
    checks = [
        _kek_file(request),
        _vault_kek(request, store),
        _safe("require_mfa_admins", lambda: _mfa_policy(svc)),
        _check(
            "admins_without_mfa",
            "warn" if no_mfa else "ok",
            f"{len(no_mfa)} admin(s) without MFA." if no_mfa else "Every admin has MFA.",
            "Ask them to enrol, or reset and re-enrol." if no_mfa else "",
            usernames=no_mfa,
        ),
        _check(
            "local_admins",
            "fail" if local_admins == 0 else "warn" if local_admins == 1 else "ok",
            f"{local_admins} active local admin(s) for break-glass access.",
            "Add a second local admin." if local_admins < 2 else "",
            count=local_admins,
        ),
        *_chains(store),
        _backup_age(request),
        _check(
            "splunk_tls_verify",
            "warn",
            "The engine does not verify the sandbox Splunk certificate (threat model R2).",
            "Planned: CA bundles per environment (Phase 17).",
        ),
        _safe("ldap_tls", lambda: _ldap(svc)),
        _check(
            "tokens_expiring",
            "warn" if expiring else "ok",
            f"{expiring} API token(s) expire within {HEALTH_TOKEN_DAYS} days."
            if expiring
            else f"No API token expires within {HEALTH_TOKEN_DAYS} days.",
            "Create replacements under API tokens." if expiring else "",
            count=expiring,
        ),
        _safe("placeholders", lambda: _placeholders(request, svc)),
        _check(
            "debug_logging",
            "warn" if debug else "ok",
            "Debug logging is on." if debug else "Debug logging is off.",
            "Set PARSEMAXXING_LOG_LEVEL=INFO." if debug else "",
        ),
    ]
    found = {c["status"] for c in checks}
    worst = next((s for s in ("fail", "warn", "unknown") if s in found), "ok")
    return {"status": worst, "checks": checks}


@router.get("/security/health")
def get_security_health(_: Admin, request: Request, store: StoreDep) -> dict:
    return security_health(request, store)


@router.post("/security/health/verify")
def verify_integrity(who: AdminSession, request: Request, store: StoreDep) -> dict:
    """Walk both hash chains now and record the result (counts and ids, no content)."""
    rate_limit("verify", who.user_id)
    ledger = db.verify_ledger(store.conn)
    audit = events.verify(store.conn)
    detail = {
        name: {
            "rows": r["rows"],
            "problems": len(r["problems"]),
            "first_problem_id": r["problems"][0]["id"] if r["problems"] else None,
            "head_id": r["head"]["id"],
        }
        for name, r in (("ledger", ledger), ("auth_events", audit))
    }
    ok = not (ledger["problems"] or audit["problems"])
    events.record(
        store.conn,
        "integrity_verify",
        "success" if ok else "failure",
        who.username,
        who.user_id,
        client_ip(request),
        **detail,
    )
    return security_health(request, store)


# --- About -----------------------------------------------------------------------------------


def _licence() -> str:
    for path in (
        Path(parsemaxxing.__file__).resolve().parents[1] / "LICENSE",
        config.REPO / "LICENSE",
    ):
        try:
            with path.open(encoding="utf-8") as f:
                return f.readline().strip()[:100] or "unknown"
        except OSError:
            continue
    return "unknown"


@router.get("/about")
def about(_: Viewer, request: Request, store: StoreDep) -> dict:
    try:
        version = metadata.version("parsemaxxing")
    except metadata.PackageNotFoundError:
        version = "unknown"
    applied = [
        r["name"]
        for r in store.conn.execute("SELECT name FROM schema_migrations ORDER BY name").fetchall()
    ]
    known = sorted(p.name for p in db.MIGRATIONS.glob("*.sql"))
    return {
        "version": version,
        "commit": request.app.state.commit,
        "migrations": {"applied": applied, "pending": [m for m in known if m not in applied]},
        "licence": _licence(),
        "third_party_notices": "THIRD_PARTY_NOTICES.md",
        "splunk_supported": "10.2 and later",
    }


# --- Needs you -------------------------------------------------------------------------------


def _jobs(store: db.Store, statuses: tuple[str, ...], hours: int | None = None) -> list[dict]:
    return store.conn.execute(
        "SELECT id, status, form->>'file_name' AS file_name, updated_at FROM jobs"
        " WHERE status = ANY(%(s)s)"
        " AND (%(h)s::int IS NULL OR updated_at > now() - make_interval(hours => %(h)s))"
        " ORDER BY updated_at DESC LIMIT 20",
        {"s": list(statuses), "h": hours},
    ).fetchall()


@router.get("/needs-you")
def needs_you(p: Viewer, request: Request, store: StoreDep) -> dict:
    """What needs a person now. Viewers see the same runs (they can view them) but cannot act."""
    admin = p.role == Role.ADMIN
    items = []
    for kind, rows in (
        ("profile_review", _jobs(store, ("profile_review",))),
        ("awaiting_approval", _jobs(store, ("awaiting_approval",))),
        ("run_failed", _jobs(store, FAILED, hours=24)),
    ):
        items += [
            {
                "kind": kind,
                "job": r["id"],
                "status": r["status"],
                "file_name": r["file_name"],
                "at": _iso(r["updated_at"]),
                "actionable": admin and kind != "run_failed",
            }
            for r in rows
        ]
    items += _own_tokens(store, p)
    if admin:
        status = setup_status(request, store)
        if not status["complete"]:
            left = [i["id"] for i in status["items"] if not i["done"] and not i["optional"]]
            items.append({"kind": "setup_incomplete", "open": left, "actionable": True})
    return {"items": items, "count": len(items)}


def _own_tokens(store: db.Store, p: Principal) -> list[dict]:
    rows = store.conn.execute(
        "SELECT id, name, expires_at, ceil(extract(epoch FROM expires_at - now()) / 86400)::int"
        " AS days_left FROM api_tokens WHERE user_id = %s AND revoked_at IS NULL"
        " AND expires_at > now() AND expires_at < now() + make_interval(days => %s)"
        " ORDER BY expires_at",
        (p.user_id, TOKEN_WARN_DAYS),
    ).fetchall()
    return [
        {
            "kind": "token_expiring",
            "token_id": str(r["id"]),
            "name": r["name"],
            "expires_at": _iso(r["expires_at"]),
            "days_left": r["days_left"],
            "actionable": True,
        }
        for r in rows
    ]


# --- global search ---------------------------------------------------------------------------


@router.get("/search")
def search(
    p: Viewer,
    store: StoreDep,
    q: Annotated[str, Query(min_length=1, max_length=100)],
) -> dict:
    """Runs by job id, file name or sourcetype; add-ons by app name or sourcetype. At most 50."""
    rate_limit("search", p.user_id)
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    runs = store.conn.execute(
        "SELECT id, status, form->>'file_name' AS file_name,"
        " coalesce(record->>'sourcetype', form->>'sourcetype') AS sourcetype, updated_at"
        " FROM jobs WHERE id ILIKE %(l)s OR form->>'file_name' ILIKE %(l)s"
        " OR record->>'sourcetype' ILIKE %(l)s OR form->>'sourcetype' ILIKE %(l)s"
        " ORDER BY updated_at DESC LIMIT %(n)s",
        {"l": like, "n": SEARCH_CAP},
    ).fetchall()
    tas = store.conn.execute(
        "SELECT app, sourcetype, current_version FROM tas"
        " WHERE app ILIKE %(l)s OR sourcetype ILIKE %(l)s ORDER BY app LIMIT %(n)s",
        {"l": like, "n": SEARCH_CAP},
    ).fetchall()
    results = [
        {
            "kind": "run",
            "job": r["id"],
            "status": r["status"],
            "file_name": r["file_name"],
            "sourcetype": r["sourcetype"],
            "at": _iso(r["updated_at"]),
        }
        for r in runs
    ] + [
        {
            "kind": "addon",
            "app": t["app"],
            "sourcetype": t["sourcetype"],
            "version": t["current_version"],
        }
        for t in tas
    ]
    return {"results": results[:SEARCH_CAP], "truncated": len(results) > SEARCH_CAP}
