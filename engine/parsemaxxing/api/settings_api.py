"""Settings API over the settings service (design 7.5): group schemas, effective values with
their source, writes with optimistic versions, history, export and import with a diff, and the
LLM and sandbox Splunk connection tests. Mounted by api/app.py.

- Secret fields are write-only: a value sent here goes into the vault at the same scope and the
  setting holds its id; reads show only `{"set": bool, "updated_at"}`.
- Groups with their own routes (DEDICATED) are listed but not read or written here: the LDAP
  group has the endpoint-change rules of /auth/ldap (bind password re-entered, sessions ended).
- Scopes: the platform, an environment from the environments table, and a client of a shared
  environment it belongs to; anything else is 404. The splunk group is set only for `lab`.
- Every change is in `settings_history` (service and vault) and in `auth_events`, refused
  ones too (audited after the rollback).
- Writes, export, import and the connection tests need an admin *session* (no API token);
  changing the `auth` group also needs the admin's current password.
- An endpoint change (llm.base_url, splunk.host or port) must re-enter its secrets in the same
  body, as LDAP's bind password does, so a connection test never sends a stored key or token
  to a new endpoint; with the secret managed by an environment variable it is refused, and an
  import never changes an endpoint (appsec H1).
- Accepted (appsec L3): the Splunk test tells an admin session whether a host and port answer
  (a port oracle). Admin-only, audited, and the admin can set those values anyway.
"""

import dataclasses
import hashlib
import json
import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

import openai
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field
from splunklib import binding

from parsemaxxing import config
from parsemaxxing.auth import events
from parsemaxxing.auth.model import Role
from parsemaxxing.auth.policy import AdminSession, StoreDep, Viewer, auth_for, client_ip
from parsemaxxing.secrets import Vault, VaultError
from parsemaxxing.settings import (
    PLATFORM,
    ConflictError,
    LlmSettings,
    Scope,
    SettingsError,
    SettingsGroup,
    SettingsService,
    SplunkSettings,
)
from parsemaxxing.settings.service import ExportDoc
from parsemaxxing.tools import splunk_client

log = logging.getLogger("parsemaxxing.api.settings")
router = APIRouter()
DEDICATED = {"ldap": "/auth/ldap"}
ADMIN_HISTORY = ("ldap", "auth", "vault")  # history rows only admins see
# group -> (endpoint fields, (secret field, its variable), the scope the endpoint is used at,
# message when the secrets are not re-entered)
ENDPOINTS: dict[str, tuple[tuple[str, ...], tuple[tuple[str, str], ...], Scope, str]] = {
    "llm": (
        ("base_url",),
        (("api_key", "LLM_API_KEY"),),
        PLATFORM,
        "Enter the API key again when you change the base URL.",
    ),
    "splunk": (
        ("host", "port"),
        (("search_token", "SPLUNK_SEARCH_TOKEN"), ("deploy_token", "SPLUNK_DEPLOY_TOKEN")),
        Scope(config.V1_ENVIRONMENT),
        "Enter both Splunk tokens again (for the environment) when you change the host or port.",
    ),
}
ENDPOINT_FIELDS = {(g, f) for g, (fields, *_) in ENDPOINTS.items() for f in fields}
SECRET_MAX = 8192
TEST_TIMEOUT_S = 15
SPLUNK_MIN_VERSION = (10, 2)
GroupName = Annotated[str, PathParam(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
FieldName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
ScopeName = Annotated[str, Field(pattern=r"^([a-z0-9][a-z0-9_-]{0,62})?$")]
ScopeQuery = Annotated[str, Query(pattern=r"^([a-z0-9][a-z0-9_-]{0,62})?$")]
Password = Annotated[str, Field(min_length=1, max_length=1024)]
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SettingsBody(_Body):
    values: dict[FieldName, Any] = Field(default_factory=dict, max_length=40)
    unset: list[FieldName] = Field(default_factory=list, max_length=40)  # reset to inherited
    expected_version: Annotated[int, Field(ge=0)]  # from GET; 0 when nothing is set here yet
    environment: ScopeName = ""
    client: ScopeName = ""
    current_password: Password | None = None  # the admin's own; required for the auth group


class ImportBody(_Body):
    doc: ExportDoc  # an export (format parsemaxxing-settings/1)
    environment: ScopeName = ""
    client: ScopeName = ""
    plan: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None  # apply only
    current_password: Password | None = None  # apply: required when it changes the auth group


# --- helpers ---------------------------------------------------------------------------------


def _scope(store, environment: str, client: str) -> Scope:
    """An existing environment, and a client only of a shared environment it belongs to."""
    if client and not environment:
        raise HTTPException(404, "no such environment")
    if environment:
        found = store.conn.execute(
            "SELECT e.model, ec.customer_id FROM environments e LEFT JOIN environment_customers"
            " ec ON ec.environment_id = e.id AND ec.customer_id = %s WHERE e.id = %s",
            (client, environment),
        ).fetchone()
        if found is None:
            raise HTTPException(404, "no such environment")
        if client and found["customer_id"] is None:
            raise HTTPException(404, "no such client in this environment")
    return Scope(environment, client)


def _group_at(cls: type[SettingsGroup], scope: Scope) -> None:
    """The splunk group is the v1 sandbox's connection; other environments have nodes."""
    if cls.GROUP == "splunk" and scope.environment not in ("", config.V1_ENVIRONMENT):
        raise HTTPException(422, "Set this environment's Splunk connection on its nodes.")


def _group(name: str) -> type[SettingsGroup]:
    if name in DEDICATED:
        raise HTTPException(404, f"the {name} settings are at {DEDICATED[name]}")
    cls = SettingsGroup.registry.get(name)
    if cls is None:
        raise HTTPException(404, "no such settings group")
    return cls


def _service(request: Request, store) -> SettingsService:
    return SettingsService(store.conn, request.app.state.environ)


def _vault(request: Request, store) -> Vault:
    try:
        return Vault(store.conn, request.app.state.kek())
    except VaultError:
        raise HTTPException(503, "The engine cannot open the vault.") from None


def _layer(scope: Scope, source: str) -> Scope:
    """The scope a resolved value came from."""
    return {"platform": PLATFORM, "environment": Scope(scope.environment)}.get(source, scope)


def _secret_info(store, ref: str | None, scope: Scope) -> dict:
    if not ref:
        return {}
    row = store.conn.execute(
        "SELECT version, updated_at FROM secrets WHERE id = %s AND environment = %s"
        " AND client = %s",
        (ref, scope.environment, scope.client),
    ).fetchone()
    return {"version": row["version"], "updated_at": row["updated_at"]} if row else {}


def _view(request: Request, store, cls: type[SettingsGroup], scope: Scope) -> dict:
    svc = _service(request, store)
    try:
        explained = svc.explain(cls, scope)
        model = svc.get(cls, scope)
        stored, version = svc.stored(cls, scope)
    except SettingsError as e:  # messages name fields and variables, never secret values
        raise HTTPException(409, str(e)) from None
    fields = {}
    for name, eff in explained.items():
        meta = cls.meta(name)
        out = {
            "source": eff.source,
            "read_only": eff.read_only,
            "secret": eff.secret,
            "set_here": name in stored,
            "settable_here": scope.level in meta["scopes"] and not eff.read_only,
        }
        if eff.secret:
            info = {}
            if eff.source != "environment variable":
                info = _secret_info(store, getattr(model, name), _layer(scope, eff.source))
            updated = info.get("updated_at")
            out["value"] = {"set": bool(eff.value), "updated_at": _iso(updated)}
        else:
            out["value"] = eff.value
        fields[name] = out
    return {
        "group": cls.GROUP,
        "scope": {"environment": scope.environment, "client": scope.client, "level": scope.level},
        "version": version,
        "fields": fields,
    }


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _schema(cls: type[SettingsGroup]) -> dict:
    js = cls.model_json_schema()
    defaults = cls().model_dump(mode="json")
    fields = []
    for name in cls.model_fields:
        meta = cls.meta(name)
        prop = {k: v for k, v in js["properties"][name].items() if k != "pmx"}
        fields.append(
            {
                "name": name,
                "secret": meta["secret"],
                "scopes": list(meta["scopes"]),
                "env": meta["env"],  # the variable's name, never its value
                "default": None if meta["secret"] else defaults[name],
                "schema": prop,
            }
        )
    out: dict = {"group": cls.GROUP, "version": cls.VERSION, "fields": fields}
    if "$defs" in js:
        out["defs"] = js["$defs"]
    if cls.GROUP in DEDICATED:
        out["route"] = DEDICATED[cls.GROUP]
    return out


def _audit(request: Request, store, who, event: str, outcome: str = "success", **detail) -> None:
    events.record(
        store.conn, event, outcome, who.username, who.user_id, client_ip(request), **detail
    )


def _plan_hash(scope: Scope, changes: list) -> str:
    body = [
        [scope.environment, scope.client],
        [[c.group, c.field, c.old, c.new] for c in changes],
    ]
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


# --- schema, values, history -----------------------------------------------------------------


@router.get("/settings/groups")
def groups(_: Viewer) -> list[dict]:
    return [_schema(cls) for _, cls in sorted(SettingsGroup.registry.items())]


@router.get("/settings/history")
def history(
    p: Viewer,
    store: StoreDep,
    group: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_]{0,62}$")] = None,
    environment: ScopeQuery = "",
    client: ScopeQuery = "",
    all_scopes: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[int | None, Query(ge=1)] = None,
) -> list[dict]:
    """Newest first. Secret changes show only that they happened (no value, `redacted`).
    Viewers do not see the ldap, auth and vault rows."""
    scope = None if all_scopes else _scope(store, environment, client)
    exclude = () if p.role == Role.ADMIN else ADMIN_HISTORY
    rows = SettingsService(store.conn, {}).history(scope, group, limit, before, exclude)
    return [
        {
            "id": r["id"],
            "at": _iso(r["at"]),
            "actor": r["actor"],
            "environment": r["environment"],
            "client": r["client"],
            "group": r["grp"],
            "field": r["field"],
            "action": r["action"],
            "old": None if r["redacted"] else r["old_value"],
            "new": None if r["redacted"] else r["new_value"],
            "redacted": r["redacted"],
        }
        for r in rows
    ]


@router.get("/settings/export")
def export(
    who: AdminSession, request: Request, store: StoreDep, environment: ScopeQuery = ""
) -> dict:
    doc = _service(request, store).export(_scope(store, environment, ""))
    doc["groups"] = {k: v for k, v in doc["groups"].items() if k not in DEDICATED}
    _audit(request, store, who, "settings_export", scope=environment or "platform")
    return doc


def _import_plan(request: Request, store, body: ImportBody):
    if bad := set(body.doc.groups) & set(DEDICATED):
        raise HTTPException(422, f"an import cannot change {', '.join(sorted(bad))} settings")
    scope = _scope(store, body.environment, body.client)
    if "splunk" in body.doc.groups:
        _group_at(SplunkSettings, scope)
    svc = _service(request, store)
    try:
        changes = svc.plan_import(body.doc.model_dump(), scope)
    except SettingsError as e:
        raise HTTPException(422, str(e)) from None
    if endpoints := sorted({f"{c.group}.{c.field}" for c in changes} & _dotted(ENDPOINT_FIELDS)):
        raise HTTPException(
            422,
            f"An import cannot change {', '.join(endpoints)}: set it on its settings page"
            " together with its key or tokens.",
        )
    return svc, scope, changes


def _dotted(pairs: set[tuple[str, str]]) -> set[str]:
    return {f"{g}.{f}" for g, f in pairs}


def _changes(changes: list) -> list[dict]:
    return [{"group": c.group, "field": c.field, "old": c.old, "new": c.new} for c in changes]


@router.post("/settings/import/plan")
def import_plan(body: ImportBody, _: AdminSession, request: Request, store: StoreDep) -> dict:
    """The diff an import would apply; nothing is written. Send `plan` back to apply it."""
    _, scope, changes = _import_plan(request, store, body)
    return {"changes": _changes(changes), "plan": _plan_hash(scope, changes)}


@router.post("/settings/import/apply")
def import_apply(body: ImportBody, who: AdminSession, request: Request, store: StoreDep) -> dict:
    if body.plan is None:
        raise HTTPException(422, "review the diff first (import/plan) and send its plan")
    where = body.environment or "platform"
    try:
        svc, scope, changes = _import_plan(request, store, body)
        if any(c.group == "auth" for c in changes):
            _reauth(request, store, who, body.current_password)
        with store.conn.transaction():
            applied = svc.apply_import(body.doc.model_dump(), scope, who.username)
            # the plan is checked against what was applied, inside the transaction: a change
            # made between the review and now rolls this back
            if _plan_hash(scope, applied) != body.plan:
                raise HTTPException(409, "The settings changed since the diff. Review it again.")
            _audit(
                request,
                store,
                who,
                "settings_import",
                scope=where,
                fields=sorted(f"{c.group}.{c.field}" for c in applied)[:100],
            )
    except (SettingsError, VaultError, HTTPException) as e:
        err = _http(e)
        _audit(
            request, store, who, "settings_import", "failure", scope=where, status=err.status_code
        )
        raise err from None
    return {"applied": len(applied), "changes": _changes(applied)}


@router.get("/settings/{group}")
def get_group(
    group: GroupName,
    _: Viewer,
    request: Request,
    store: StoreDep,
    environment: ScopeQuery = "",
    client: ScopeQuery = "",
) -> dict:
    return _view(request, store, _group(group), _scope(store, environment, client))


@router.put("/settings/{group}")
def put_group(
    group: GroupName, body: SettingsBody, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    cls, scope = _group(group), _scope(store, body.environment, body.client)
    where = scope.environment or "platform"
    values = dict(body.values)
    secret_values = {k: v for k, v in values.items() if k in cls.secret_fields()}
    try:
        _group_at(cls, scope)
        for name, value in secret_values.items():
            _check_secret_value(request, cls, scope, name, value)
        if cls.GROUP == "auth" and (values or body.unset):
            _reauth(request, store, who, body.current_password)
        svc = _service(request, store)
        with store.conn.transaction():  # a refused change also drops the vault write
            before = _endpoint(svc, cls)
            if secret_values:
                vault = _vault(request, store)
                for name, value in secret_values.items():
                    values[name] = vault.put(scope, f"{cls.GROUP}.{name}", value, who.username)
            svc.set(
                cls,
                scope,
                values,
                who.username,
                unset=tuple(body.unset),
                expected_version=body.expected_version,
                rotated=tuple(secret_values),
            )
            if before is not None and before[0] != _endpoint(svc, cls)[0]:
                _check_endpoint(request, cls, scope, set(secret_values), before[1])
            _audit(
                request,
                store,
                who,
                "settings_change",
                group=cls.GROUP,
                scope=where,
                fields=sorted(body.values),
                unset=sorted(body.unset),
            )
    except (SettingsError, VaultError, HTTPException) as e:
        err = _http(e)
        _audit(  # after the rollback, so a refused change is on record too
            request,
            store,
            who,
            "settings_change",
            "failure",
            group=cls.GROUP,
            scope=where,
            fields=sorted(body.values),
            unset=sorted(body.unset),
            status=err.status_code,
        )
        raise err from None
    return _view(request, store, cls, scope)


def _http(e: Exception) -> HTTPException:
    if isinstance(e, HTTPException):
        return e
    if isinstance(e, ConflictError):
        return HTTPException(409, "These settings changed meanwhile. Reload and try again.")
    if isinstance(e, VaultError):
        return HTTPException(503, "The engine cannot open the vault.")
    return HTTPException(422, str(e))  # SettingsError: names fields, never values


def _check_secret_value(request: Request, cls, scope: Scope, name: str, value: Any) -> None:
    """Before any vault write: the shape, the scope, and no variable managing it (M1)."""
    if not isinstance(value, str) or not 1 <= len(value) <= SECRET_MAX:
        raise HTTPException(422, f"{name}: a secret is 1 to {SECRET_MAX} characters")
    if _CONTROL.search(value):
        raise HTTPException(422, f"{name}: a secret is one line without control characters")
    meta = cls.meta(name)
    if scope.level not in meta["scopes"]:
        raise HTTPException(422, f"{cls.GROUP}.{name} cannot be set for a {scope.level}")
    if meta["env"] and request.app.state.environ.get(meta["env"]):
        raise HTTPException(
            422, f"{cls.GROUP}.{name} is managed by environment variable {meta['env']}"
        )


def _reauth(request: Request, store, who, password: str | None) -> None:
    """Sign-in, lockout and MFA settings: the admin enters their own password again."""
    if not password:
        raise HTTPException(422, "Enter your current password to change sign-in settings.")
    auth_for(request, store)._check_password(who, password, client_ip(request))


def _endpoint(svc: SettingsService, cls: type[SettingsGroup]) -> tuple | None:
    """(the endpoint a connection test would use, the secret fields set for it), as resolved
    now; None for a group without an endpoint."""
    if cls.GROUP not in ENDPOINTS:
        return None
    fields, secrets, target, _ = ENDPOINTS[cls.GROUP]
    model = svc.get(cls, target)
    return tuple(getattr(model, f) for f in fields), {n for n, _ in secrets if getattr(model, n)}


def _check_endpoint(request: Request, cls, scope: Scope, sent: set[str], stored: set[str]) -> None:
    """The endpoint changed: every secret that would be sent there must be in this body. A
    secret that is not set has nothing to leak; one from a variable cannot be re-entered here."""
    _, secrets, target, message = ENDPOINTS[cls.GROUP]
    env = request.app.state.environ
    if managed := [var for _, var in secrets if env.get(var)]:
        raise HTTPException(
            422,
            f"The {'key' if cls.GROUP == 'llm' else 'tokens'} come from {', '.join(managed)}:"
            " change this endpoint in the environment too, or remove the variable first.",
        )
    if stored - sent or (stored and scope != target):
        raise HTTPException(422, message)


# --- connection tests (admin) ----------------------------------------------------------------


@contextmanager
def _secret(request: Request, store, var: str, ref: str | None, scope: Scope) -> Iterator[str]:
    """The secret's variable when set and non-empty (the override wins), else the vault."""
    if value := request.app.state.environ.get(var):
        yield value
        return
    if not ref:
        raise HTTPException(409, "Set the key or token first.")
    try:
        with _vault(request, store).use(ref, scope) as p:
            yield p.text()
    except VaultError:
        raise HTTPException(503, "The engine cannot open the vault.") from None


def fingerprint(request: Request, store, kind: str) -> str:
    """What a connection test tested: the settings and secret versions (never a value). The
    setup checklist counts a test only while this is unchanged."""
    svc = _service(request, store)
    env = request.app.state.environ
    if kind == "llm":
        s = svc.get(LlmSettings, PLATFORM)
        parts: list = [str(s.base_url), s.model, _ref_state(store, env, "LLM_API_KEY", s.api_key)]
    else:
        lab = Scope(config.V1_ENVIRONMENT)
        t = svc.get(SplunkSettings, lab)
        parts = [
            t.host,
            t.port,
            _ref_state(store, env, "SPLUNK_SEARCH_TOKEN", t.search_token, lab),
            _ref_state(store, env, "SPLUNK_DEPLOY_TOKEN", t.deploy_token, lab),
        ]
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()


def _ref_state(store, env: dict, var: str, ref: str | None, scope: Scope = PLATFORM) -> str:
    if env.get(var):
        return "environment variable"
    info = _secret_info(store, ref, scope)
    return f"{ref}:{info.get('version')}" if info else ""


def llm_call(base_url: str, model: str, key: str, timeout: float) -> dict:
    """One tiny completion. Tests replace this (no network in tests)."""
    client = openai.OpenAI(api_key=key, base_url=base_url, timeout=timeout, max_retries=0)
    resp = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": "Reply with the word OK."}],
        max_tokens=64,
    )
    usage = getattr(resp, "usage", None)
    return {"tokens": (usage.prompt_tokens + usage.completion_tokens) if usage else None}


LLM_FAILURES: list[tuple[type[Exception], str, str]] = [
    (openai.AuthenticationError, "auth", "The provider refused the API key."),
    (openai.PermissionDeniedError, "auth", "The provider refused the API key for this model."),
    (openai.NotFoundError, "not_found", "The base URL or the model was not found."),
    (openai.RateLimitError, "rate_limited", "The provider is rate limiting. Try again later."),
    (openai.BadRequestError, "bad_request", "The provider refused the request (check the model)."),
    (openai.APITimeoutError, "timeout", "The provider did not answer in time."),
    (openai.APIConnectionError, "unreachable", "Could not connect to the base URL."),
    (openai.APIStatusError, "provider_error", "The provider answered with an error."),
]


@router.post("/settings/llm/test")
def test_llm(who: AdminSession, request: Request, store: StoreDep) -> dict:
    s = _service(request, store).get(LlmSettings, PLATFORM)
    if not (s.base_url and s.model):
        raise HTTPException(409, "Set the base URL and the model first.")
    if store.kill_switch():
        raise HTTPException(409, "The kill switch is on: model calls are stopped.")
    config_hash = fingerprint(request, store, "llm")
    started = time.monotonic()
    reason, message, result = "", "", {}
    with _secret(request, store, "LLM_API_KEY", s.api_key, PLATFORM) as key:
        try:
            result = llm_call(str(s.base_url), s.model, key, TEST_TIMEOUT_S)
        except Exception as e:  # noqa: BLE001 - every failure is a generic result, never text
            reason, message = next(
                ((r, m) for t, r, m in LLM_FAILURES if isinstance(e, t)),
                ("failed", "The test failed. See the engine log for the request id."),
            )
            log.info("llm test failed: %s", type(e).__name__)  # the type only: no key, no URL
    latency = int((time.monotonic() - started) * 1000)
    ok = not reason
    _audit(
        request,
        store,
        who,
        "settings_test",
        "success" if ok else "failure",
        kind="llm",
        config=config_hash,
        reason=reason or None,
        latency_ms=latency,
    )
    return {
        "ok": ok,
        "reason": reason or None,
        "message": message or "The provider answered.",
        "latency_ms": latency,
        "tokens": result.get("tokens"),
        "model": s.model,
    }


def splunk_call(settings: config.Settings, token: str, timeout: float) -> dict:
    """server/info and whether the CIM add-on is installed. Tests replace this."""
    service = splunk_client.connect(settings, token, timeout=int(timeout))
    info = service.info
    try:
        cim = "Splunk_SA_CIM" in service.apps
    except Exception:  # noqa: BLE001 - a token without app read: unknown, not a failure
        cim = None
    return {"version": str(info.get("version", "")), "cim_installed": cim}


def _splunk_failure(e: Exception) -> tuple[str, str]:
    if isinstance(e, binding.HTTPError) and e.status in (401, 403):
        return "auth", "Splunk refused the token."
    if isinstance(e, binding.HTTPError):
        return "splunk_error", f"Splunk answered HTTP {e.status}."
    if isinstance(e, TimeoutError):
        return "timeout", "Splunk did not answer in time."
    if isinstance(e, OSError):
        return "unreachable", "Could not connect to the Splunk management port."
    return "failed", "The test failed. See the engine log for the request id."


def _version_ok(version: str) -> bool | None:
    m = re.match(r"(\d+)\.(\d+)", version)
    return (int(m[1]), int(m[2])) >= SPLUNK_MIN_VERSION if m else None


@router.post("/settings/splunk/test")
def test_splunk(who: AdminSession, request: Request, store: StoreDep) -> dict:
    """Both tokens against the sandbox (environment `lab`): server/info, version, CIM add-on.
    TLS: the engine does not verify the sandbox certificate yet (threat model R2)."""
    lab = Scope(config.V1_ENVIRONMENT)
    t = _service(request, store).get(SplunkSettings, lab)
    if not t.host:
        raise HTTPException(409, "Set the Splunk host first.")
    target = dataclasses.replace(request.app.state.settings, splunk_host=t.host, splunk_port=t.port)
    config_hash = fingerprint(request, store, "splunk")
    tokens = {}
    found: dict = {}
    for name, var, ref in (
        ("search", "SPLUNK_SEARCH_TOKEN", t.search_token),
        ("deploy", "SPLUNK_DEPLOY_TOKEN", t.deploy_token),
    ):
        started = time.monotonic()
        try:
            with _secret(request, store, var, ref, lab) as token:
                try:
                    found = splunk_call(target, token, TEST_TIMEOUT_S) | found
                    reason, message = "", "Connected."
                except Exception as e:  # noqa: BLE001 - generic result, never Splunk's text
                    reason, message = _splunk_failure(e)
                    log.info("splunk test (%s) failed: %s", name, type(e).__name__)
        except HTTPException as e:
            if e.status_code != 409:
                raise
            reason, message = "not_set", "Set this token first."
        tokens[name] = {
            "ok": not reason,
            "reason": reason or None,
            "message": message,
            "latency_ms": int((time.monotonic() - started) * 1000),
        }
    ok = all(v["ok"] for v in tokens.values())
    version = found.get("version") or None
    _audit(
        request,
        store,
        who,
        "settings_test",
        "success" if ok else "failure",
        kind="splunk",
        config=config_hash,
        reasons={k: v["reason"] for k, v in tokens.items()},
    )
    return {
        "ok": ok,
        "tokens": tokens,
        "version": version,
        "version_supported": _version_ok(version) if version else None,
        "cim_installed": found.get("cim_installed"),
        "tls_verify": False,  # R2: shown as a warning in Security health
        "host": t.host,
        "port": t.port,
    }
