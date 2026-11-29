"""LLM providers, per-agent assignments and model budgets over HTTP (design 7.6). Mounted by
api/app.py; the registry lives in orchestrator/providers.py (migration 010).

- Reads are Viewer; writes and the provider test need an admin session (no API tokens) and are
  audited in `auth_events`, refused ones too.
- A provider key is write-only: it goes into the vault (platform scope, `llm_provider_<id>`);
  responses say only whether it is set and when it changed. Changing the base URL while a key
  is set needs the key again, so a stored key never goes to a new endpoint.
- Changing the endpoint or model clears the probe; an agent can only be assigned providers
  whose last probe passed.
- With an empty registry the v1 provider from the `llm` settings group is shown as the
  read-only provider `default` (edited on the LLM settings form, tested here).
"""

import dataclasses
import secrets as pysecrets
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi import Path as PathParam
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

from parsemaxxing.api.settings_api import _audit, _iso, _secret, _vault
from parsemaxxing.auth.policy import AdminSession, StoreDep, Viewer
from parsemaxxing.llm import AGENTS, PRESETS, Provider, probe, v1_provider
from parsemaxxing.llm.client import V1_PROVIDER_ID
from parsemaxxing.orchestrator import providers as reg
from parsemaxxing.secrets import VaultError
from parsemaxxing.settings import (
    PLATFORM,
    LlmSettings,
    RunSettings,
    SettingsService,
)

router = APIRouter()
SLUG = r"^[a-z0-9][a-z0-9_-]{0,62}$"
ProviderPath = Annotated[str, PathParam(pattern=SLUG)]
AgentPath = Annotated[str, PathParam(pattern=r"^[a-z_]{1,32}$")]
ProviderId = Annotated[str, Field(pattern=SLUG)]
# write-only; one line, no control characters
ApiKey = Annotated[str, Field(min_length=1, max_length=8192, pattern=r"^[^\x00-\x1f\x7f]+$")]
PROBE_TIMEOUT_S = 30  # per mode; the Test button must not hang on a provider's long timeout
# fields whose change makes the last probe meaningless
PROBED = ("base_url", "kind", "model", "azure_deployment", "azure_api_version")
TESTED_FIRST = "Test this provider before assigning it"

_fields: dict[str, Any] = {
    n: (f.annotation, f) for n, f in Provider.model_fields.items() if n not in reg.CONFIG_EXCLUDE
}
_fields["preset"] = (str | None, Field(None, max_length=100))
ProviderFields = create_model(
    "ProviderFields", __config__=ConfigDict(extra="forbid"), **_fields
)  # Provider's fields minus id, key reference and probe; Provider itself checks the rest


class NewProvider(ProviderFields):  # type: ignore[misc,valid-type]
    id: ProviderId
    api_key: ApiKey | None = None


class ProviderUpdate(ProviderFields):  # type: ignore[misc,valid-type]
    id: ProviderId | None = None  # the UI may send it; it must equal the path id (immutable)
    expected_version: Annotated[int, Field(ge=1)]
    api_key: ApiKey | None = None  # omitted: keep the stored key


class AssignmentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary: ProviderId
    fallback: ProviderId | None = None
    expected_version: Annotated[int, Field(ge=0)]  # 0: the agent has no assignment yet


# --- helpers ---------------------------------------------------------------------------------


@contextmanager
def _audited(request: Request, store, who, event: str, **detail) -> Iterator[dict]:
    """Audit the write: success, or failure with the status after the rollback. The block may
    add detail (field names and endpoints, never a key) to the dict it gets."""
    extra = dict(detail)
    try:
        yield extra
    except VaultError:
        _audit(request, store, who, event, "failure", status=503, **extra)
        raise HTTPException(503, "The engine cannot open the vault.") from None
    except HTTPException as e:
        _audit(request, store, who, event, "failure", status=e.status_code, **extra)
        raise
    _audit(request, store, who, event, **extra)


def _provider(provider_id: str, body: BaseModel, key_ref: str | None) -> Provider:
    values = body.model_dump(include=set(_fields))
    try:
        return Provider(id=provider_id, api_key_secret=key_ref, **values)
    except ValidationError as e:  # field names, or our own validator's text: never input
        problems = sorted(
            {
                ".".join(map(str, x["loc"])) or x["msg"].removeprefix("Value error, ")
                for x in e.errors()
            }
        )
        raise HTTPException(422, f"invalid provider: {'; '.join(problems)}") from None


def _used_by(store, provider_id: str) -> list[str]:
    return [
        r["agent"]
        for r in store.conn.execute(
            "SELECT agent FROM llm_assignments WHERE primary_provider = %s"
            " OR fallback_provider = %s ORDER BY agent",
            (provider_id, provider_id),
        )
    ]


def _out(r: dict, used_by: list[str]) -> dict:
    return {
        "id": r["id"],
        **reg.to_provider(r).model_dump(mode="json", exclude=reg.CONFIG_EXCLUDE),
        "api_key_set": bool(r["api_key_secret"]),
        "api_key_updated_at": _iso(r.get("key_updated_at")),
        "probe": r["probe"],
        "used_by": used_by,
        "source": "registry",
        "problem": None,
        "version": r["version"],
        "updated_at": _iso(r["updated_at"]),
    }


def _one(store, provider_id: str) -> dict:
    r = next((x for x in reg.rows(store.conn) if x["id"] == provider_id), None)
    if r is None:
        raise HTTPException(404, "no such provider")
    return _out(r, _used_by(store, provider_id))


def _v1(request: Request, store) -> dict:
    """The read-only `default` row built from the `llm` settings group."""
    svc = SettingsService(store.conn, request.app.state.environ)
    s = svc.get(LlmSettings, PLATFORM)
    out: dict = {
        n: None if f.is_required() else f.default
        for n, f in Provider.model_fields.items()
        if n not in reg.CONFIG_EXCLUDE
    }
    key = request.app.state.environ.get("LLM_API_KEY")
    info = store.conn.execute(
        "SELECT updated_at FROM secrets WHERE id::text = %s AND environment = '' AND client = ''",
        (str(s.api_key or ""),),
    ).fetchone()
    out |= {
        "name": "Default (llm settings)",
        "base_url": str(s.base_url) if s.base_url else None,
        "model": s.model,
        "hosting": "hosted",
    }
    return {
        "id": V1_PROVIDER_ID,
        **out,
        "api_key_set": bool(key or s.api_key),
        "api_key_updated_at": _iso(info["updated_at"]) if info and not key else None,
        "probe": None,
        "used_by": list(AGENTS),
        "source": "v1",
        # why the engine cannot use it as configured, or None
        "problem": (
            f"{reg.V1_HTTP}." if str(s.base_url or "").lower().startswith("http://") else None
        ),
        "version": svc.stored(LlmSettings, PLATFORM)[1],
        "updated_at": None,
    }


# --- presets and providers -------------------------------------------------------------------


@router.get("/llm/presets")
def presets(_: Viewer) -> dict:
    return {"presets": [p._asdict() for p in PRESETS.values()]}


@router.get("/llm/providers")
def list_providers(_: Viewer, request: Request, store: StoreDep) -> dict:
    rows = reg.rows(store.conn)
    if not rows:
        return {"providers": [_v1(request, store)]}
    return {"providers": [_out(r, _used_by(store, r["id"])) for r in rows]}


@router.post("/llm/providers", status_code=201)
def create_provider(
    body: NewProvider, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    pid = body.id
    with _audited(request, store, who, "llm_provider_create", provider=pid) as detail:
        if pid == V1_PROVIDER_ID:
            raise HTTPException(422, "the id default is reserved for the llm settings provider")
        p = _provider(pid, body, None)
        detail |= {
            "fields": sorted(body.model_fields_set - {"api_key", "id"}),
            "base_url": str(p.base_url),
            "hosting": p.hosting,
            "api_key_set": bool(body.api_key),
        }
        if reg.row(store.conn, pid) is not None:
            raise HTTPException(409, "a provider with this id exists")
        try:
            with store.conn.transaction():
                ref = None
                if body.api_key:
                    vault = _vault(request, store)
                    ref = vault.put(PLATFORM, reg.key_name(pid), body.api_key, who.username)
                store.conn.execute(
                    "INSERT INTO llm_providers (id, config, api_key_secret, created_by,"
                    " updated_by) VALUES (%s, %s, %s, %s, %s)",
                    (pid, reg.config_of(p), ref, who.username, who.username),
                )
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, "a provider with this id exists") from None
    return _one(store, pid)


@router.put("/llm/providers/{provider_id}")
def update_provider(
    provider_id: ProviderPath,
    body: ProviderUpdate,
    who: AdminSession,
    request: Request,
    store: StoreDep,
) -> dict:
    with _audited(request, store, who, "llm_provider_update", provider=provider_id) as detail:
        r = reg.row(store.conn, provider_id)
        if r is None:
            raise HTTPException(404, "no such provider")
        if body.id is not None and body.id != provider_id:
            raise HTTPException(422, "A provider's id cannot change.")
        old = reg.to_provider(r)
        new = _provider(provider_id, body, old.api_key_secret)
        if str(new.base_url) != str(old.base_url) and r["api_key_secret"] and not body.api_key:
            raise HTTPException(422, "Enter the API key again when you change the base URL.")
        clear = any(getattr(new, f) != getattr(old, f) for f in PROBED)
        detail |= {
            "fields": sorted(f for f in _fields if getattr(new, f) != getattr(old, f)),
            "base_url": {"old": str(old.base_url), "new": str(new.base_url)},
            "hosting": {"old": old.hosting, "new": new.hosting},
            "api_key_changed": bool(body.api_key),
        }
        with store.conn.transaction():
            ref = r["api_key_secret"]
            if body.api_key:
                vault = _vault(request, store)
                ref = vault.put(PLATFORM, reg.key_name(provider_id), body.api_key, who.username)
            cur = store.conn.execute(
                "UPDATE llm_providers SET config = %s, api_key_secret = %s,"
                " probe = CASE WHEN %s THEN NULL ELSE probe END, version = version + 1,"
                " updated_by = %s, updated_at = now() WHERE id = %s AND version = %s",
                (reg.config_of(new), ref, clear, who.username, provider_id, body.expected_version),
            )
            if cur.rowcount != 1:
                raise HTTPException(409, "This provider changed meanwhile. Reload and try again.")
    return _one(store, provider_id)


@router.delete("/llm/providers/{provider_id}", status_code=204)
def delete_provider(
    provider_id: ProviderPath, who: AdminSession, request: Request, store: StoreDep
) -> Response:
    with _audited(request, store, who, "llm_provider_delete", provider=provider_id):
        r = reg.row(store.conn, provider_id)
        if r is None:
            raise HTTPException(404, "no such provider")
        if used := _used_by(store, provider_id):
            raise HTTPException(
                409, f"Used by {', '.join(used)}. Assign another provider to them first."
            )
        try:
            with store.conn.transaction():
                store.conn.execute("DELETE FROM llm_providers WHERE id = %s", (provider_id,))
                if r["api_key_secret"]:
                    # The vault has no delete (the app role cannot delete secrets): the key is
                    # destroyed by overwriting it with random bytes; nothing references it.
                    _vault(request, store).put(
                        PLATFORM,
                        reg.key_name(provider_id),
                        pysecrets.token_urlsafe(32),
                        who.username,
                    )
        except psycopg.errors.ForeignKeyViolation:  # assigned meanwhile
            raise HTTPException(409, "This provider was just assigned to an agent.") from None
    return Response(status_code=204)


@router.post("/llm/providers/{provider_id}/test")
def test_provider(
    provider_id: ProviderPath, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    with _audited(request, store, who, "llm_provider_test", provider=provider_id):
        if provider_id == V1_PROVIDER_ID and not reg.rows(store.conn):
            s = SettingsService(store.conn, request.app.state.environ).get(LlmSettings, PLATFORM)
            if not (s.base_url and s.model):
                raise HTTPException(409, "Set the base URL and the model first.")
            settings = dataclasses.replace(
                request.app.state.settings, llm_base_url=str(s.base_url), llm_model=s.model
            )
            if problem := reg.v1_problem(settings):
                raise HTTPException(409, f"{problem}.")
            p, version = v1_provider(settings), None

            def open_key(_ref: str):
                return _secret(request, store, "LLM_API_KEY", s.api_key, PLATFORM)
        else:
            r = reg.row(store.conn, provider_id)
            if r is None:
                raise HTTPException(404, "no such provider")
            p, version = reg.to_provider(r), r["version"]

            @contextmanager
            def open_key(ref: str) -> Iterator[str]:
                with _vault(request, store).use(ref, PLATFORM) as plain:
                    yield plain.text()

        if store.kill_switch():
            raise HTTPException(409, "The kill switch is on: model calls are stopped.")
        runs = SettingsService(store.conn, request.app.state.environ).get(RunSettings, PLATFORM)
        if store.tokens_today() >= runs.daily_token_budget:
            raise HTTPException(409, "The daily token budget is reached: model calls are stopped.")
        if store.cost_today() >= runs.daily_cost_cap_usd:
            raise HTTPException(409, "The daily cost cap is reached: model calls are stopped.")
        short = p.model_copy(update={"timeout_s": min(p.timeout_s, PROBE_TIMEOUT_S)})
        with store.llm_slot(runs.llm_slots, p.id, p.concurrency):  # as the worker's calls
            result = probe(short, open_key)
        store.add_day_usage(result.usage.tokens, result.usage.cost_usd)
        if version is not None:
            cur = store.conn.execute(
                "UPDATE llm_providers SET probe = %s WHERE id = %s AND version = %s",
                (Jsonb(result.model_dump(mode="json")), provider_id, version),
            )
            if cur.rowcount != 1:
                raise HTTPException(409, "This provider changed during the test. Test it again.")
    return result.model_dump(mode="json")


# --- agents ----------------------------------------------------------------------------------


@router.get("/llm/agents")
def agents(_: Viewer, request: Request, store: StoreDep) -> dict:
    rows = {a["agent"]: a for a in reg.assignment_rows(store.conn)}
    registry = {r["id"]: reg.to_provider(r) for r in reg.rows(store.conn)}
    hosted = {pid for pid, p in registry.items() if p.hosting == "hosted"}
    if not registry:
        hosted = {V1_PROVIDER_ID}
    forbidding = reg.forbidding_scopes(store.conn, request.app.state.environ)
    out = []
    for agent in AGENTS:
        a = rows.get(agent)
        primary = a["primary_provider"] if a else (None if registry else V1_PROVIDER_ID)
        fallback = a["fallback_provider"] if a else None
        blocked = [
            {"environment": s.environment, "client": s.client, "provider": pid}
            for s in forbidding
            for pid in (primary, fallback)
            if pid in hosted
        ]
        out.append(
            {
                "agent": agent,
                "primary": primary,
                "fallback": fallback,
                "version": a["version"] if a else 0,
                "built": agent in reg.BUILT,
                "blocked_by": blocked,
            }
        )
    return {"agents": out}


@router.put("/llm/agents/{agent}")
def assign(
    agent: AgentPath, body: AssignmentBody, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    with _audited(
        request, store, who, "llm_assign", agent=agent, primary=body.primary, fallback=body.fallback
    ):
        if agent not in AGENTS:
            raise HTTPException(404, "no such agent")
        if body.primary == body.fallback:
            raise HTTPException(422, "The fallback must be a different provider.")
        if body.primary == V1_PROVIDER_ID and not body.fallback and not reg.rows(store.conn):
            # the implicit v1 assignment while the registry is empty: nothing to store
            if body.expected_version != 0:
                raise HTTPException(409, "This assignment changed meanwhile. Reload and try again.")
            return next(a for a in agents(who, request, store)["agents"] if a["agent"] == agent)
        try:
            with store.conn.transaction():
                for pid in filter(None, (body.primary, body.fallback)):
                    r = reg.row(store.conn, pid, lock=True)  # no edit or delete until commit
                    if r is None:
                        raise HTTPException(422, f"unknown provider {pid}")
                    if not (r["probe"] or {}).get("ok"):
                        raise HTTPException(422, f"{TESTED_FIRST} ({pid}).")
                params = (body.primary, body.fallback, who.username, agent)
                if body.expected_version == 0:
                    cur = store.conn.execute(
                        "INSERT INTO llm_assignments (primary_provider, fallback_provider,"
                        " updated_by, agent) VALUES (%s, %s, %s, %s)"
                        " ON CONFLICT (agent) DO NOTHING",
                        params,
                    )
                else:
                    cur = store.conn.execute(
                        "UPDATE llm_assignments SET primary_provider = %s,"
                        " fallback_provider = %s, updated_by = %s, version = version + 1,"
                        " updated_at = now() WHERE agent = %s AND version = %s",
                        (*params, body.expected_version),
                    )
                if cur.rowcount != 1:
                    raise HTTPException(
                        409, "This assignment changed meanwhile. Reload and try again."
                    )
        except psycopg.errors.ForeignKeyViolation:
            raise HTTPException(409, "A provider was just deleted. Reload and try again.") from None
    return next(a for a in agents(who, request, store)["agents"] if a["agent"] == agent)


# --- budgets ---------------------------------------------------------------------------------


@router.get("/llm/usage")
def usage(_: Viewer, request: Request, store: StoreDep) -> dict:
    svc = SettingsService(store.conn, request.app.state.environ)
    runs, llm = svc.get(RunSettings, PLATFORM), svc.get(LlmSettings, PLATFORM)
    return {
        "tokens_today": store.tokens_today(),
        "cost_today_usd": store.cost_today(),
        "daily_token_budget": runs.daily_token_budget,
        "daily_cost_cap_usd": runs.daily_cost_cap_usd,
        "run_token_ceiling": llm.run_token_ceiling,
        "run_cost_cap_usd": runs.run_cost_cap_usd,
        "kill_switch": store.kill_switch(),
        "budget_hits_7d": store.budget_hits(7),
    }
