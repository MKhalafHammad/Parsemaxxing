"""Customers, environments, nodes and credentials over HTTP (design 7.1, 7.5). Mounted by
api/app.py; rows live in environments/store.py (migration 011).

- Reads are Viewer; writes, connection tests and discovery need an admin session and are
  audited in `auth_events`, refused ones too.
- Every id in a path is looked up inside its environment: another environment's node or
  credential is a 404, never its data.
- Tokens and CA bundles are write-only vault secrets in the node's own scope (the environment,
  or the client in a shared environment); a test opens them only with that scope. Responses,
  logs, audit rows and errors never carry a value. A node with tokens keeps its URL and client
  until its tokens are removed, so a stored token never goes to a new endpoint.
- Every admin-supplied URL passes `net.check_url` before anything connects to it.
- The sandbox `lab` is a row whose one node is virtual: read-only, from the `splunk` settings
  group (Settings → Sandbox Splunk), and tested there.
"""

import logging
import secrets as pysecrets
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field

from parsemaxxing import config
from parsemaxxing.api.llm_api import _audited
from parsemaxxing.api.settings_api import DEDICATED, _iso, _secret_info, _vault, fingerprint
from parsemaxxing.api.shell import _last
from parsemaxxing.auth.policy import AdminSession, StoreDep, Viewer
from parsemaxxing.environments import (
    connectivity,
    net,
    service_accounts,
    topology,
    versions,
)
from parsemaxxing.environments import store as es
from parsemaxxing.secrets import Vault
from parsemaxxing.settings import Scope, SettingsGroup, SettingsService, SplunkSettings

log = logging.getLogger("parsemaxxing.api.environments")
router = APIRouter()
LAB = config.V1_ENVIRONMENT
ENV_RE = r"^[a-z0-9][a-z0-9_-]{0,62}$"
CUSTOMER_RE = r"^[a-z0-9][a-z0-9-]{1,31}$"
UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
EnvPath = Annotated[str, PathParam(pattern=ENV_RE)]
CustomerPath = Annotated[str, PathParam(pattern=CUSTOMER_RE)]
NodePath = Annotated[str, PathParam(pattern=UUID_RE)]
KindPath = Annotated[Literal["search_token", "deploy_token"], PathParam()]
EnvId = Annotated[str, Field(pattern=ENV_RE)]
CustomerId = Annotated[str, Field(pattern=CUSTOMER_RE)]
NodeId = Annotated[str, Field(pattern=UUID_RE)]
Name = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$")]
Version = Annotated[str, Field(pattern=r"^[0-9]{1,3}(\.[0-9]{1,4}){1,3}$")]
IndexPattern = Annotated[
    str, Field(pattern=r"^([a-z0-9][a-z0-9_*-]{0,39})?<client>[a-z0-9_*-]{0,40}$")
]
IndexEntry = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_*-]{0,79}$")]
Host = Annotated[str, Field(pattern=r"^[A-Za-z0-9.:_-]{1,253}$")]
Url = Annotated[str, Field(min_length=8, max_length=300, pattern=r"^[^\x00-\x20\x7f]+$")]
# write-only; one line, no control characters
Token = Annotated[str, Field(min_length=1, max_length=8192, pattern=r"^[^\x00-\x1f\x7f]+$")]
Pem = Annotated[
    str,
    Field(
        max_length=65536,
        pattern=r"^\s*-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s-]+-----END CERTIFICATE-----\s*$",
    ),
]
Limit = Annotated[int, Query(ge=1, le=500)]
LAB_TOKENS = "The sandbox lab's tokens are set on Settings → Sandbox Splunk."
ENV_TEST_BUDGET_S = 120  # "Run all tests": later nodes are skipped once this is spent
NEEDS = frozenset(service_accounts.READ_CAPABILITIES)  # what a node's search token must hold


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CustomerFields(_Body):
    name: Name
    sample_retention_days: Annotated[int, Field(ge=0, le=30)] = 30


class NewCustomer(CustomerFields):
    id: CustomerId


class CustomerUpdate(CustomerFields):
    id: CustomerId | None = None  # the UI may send it; it must equal the path id
    expected_version: Annotated[int, Field(ge=1)]


class EnvFields(_Body):
    name: Name
    model: Literal["dedicated", "msp_shared"] | None = None
    customer_id: CustomerId | None = None
    sandbox_id: EnvId | None = None
    delivery_mode: Literal["handoff", "managed"] = "handoff"
    connected: bool = True
    splunk_version: Version | None = None
    cim_version: Version | None = None
    index_pattern: IndexPattern | None = None
    version_mismatch_blocking: bool = False


class NewEnvironment(EnvFields):
    id: EnvId
    kind: Literal["sandbox", "production"]
    clone_from: EnvId | None = None  # copies non-secret settings; never nodes or secrets


class EnvUpdate(_Body):
    """Partial: only the fields sent change (an explicit null clears one)."""

    id: EnvId | None = None  # the UI may send it; it must equal the path id
    kind: Literal["sandbox", "production"] | None = None  # immutable
    name: Name | None = None
    model: Literal["dedicated", "msp_shared"] | None = None  # immutable
    customer_id: CustomerId | None = None
    sandbox_id: EnvId | None = None
    delivery_mode: Literal["handoff", "managed"] | None = None
    connected: bool | None = None
    splunk_version: Version | None = None
    cim_version: Version | None = None
    index_pattern: IndexPattern | None = None
    version_mismatch_blocking: bool | None = None
    expected_version: Annotated[int, Field(ge=1)]


class ClientBody(_Body):
    exceptions: list[IndexEntry] = Field(default_factory=list, max_length=200)


class NodeFields(_Body):
    host: Host
    management_url: Url | None = None
    roles: list[Literal[es.ROLES]] = Field(min_length=1, max_length=8)  # type: ignore[valid-type]
    serves: list[Literal[es.SERVES]] = Field(default_factory=list, max_length=2)  # type: ignore[valid-type]
    customer_id: CustomerId | None = None
    ds_node_id: NodeId | None = None
    verify_tls: bool = True
    ca_pem: Pem | None = None  # write-only (vault); omitted on update: keep the stored one
    splunk_version: Version | None = None  # handoff-only environments; tests read it otherwise


class NodeUpdate(NodeFields):
    expected_version: Annotated[int, Field(ge=1)]
    clear_ca: bool = False


class SecretBody(_Body):
    value: Token


class DiscoverBody(_Body):
    url: Url
    token: Token
    verify_tls: bool = True
    ca_pem: Pem | None = None


class ConfirmBody(_Body):
    entry_url: Url  # the URL the token was entered for: only that node stores it
    nodes: list[NodeFields] = Field(min_length=1, max_length=100)
    token: Token


# --- helpers ---------------------------------------------------------------------------------


@contextmanager
def _write(request: Request, store, who, event: str, **detail) -> Iterator[dict]:
    """Audited (success or failure); store refusals and data-rule races become client errors."""
    with _audited(request, store, who, event, **detail) as extra:
        try:
            yield extra
        except es.Refused as e:
            raise HTTPException(e.status, e.message) from None
        except net.UnsafeUrl as e:  # written for a person; names the URL part, never a token
            raise HTTPException(422, f"management URL refused: {str(e)[:200]}") from None
        except psycopg.errors.CheckViolation:
            raise HTTPException(422, "These values break an environment rule.") from None
        except psycopg.errors.IntegrityError:
            raise HTTPException(409, "This changed meanwhile. Reload and try again.") from None


def _url(env: dict, url: str | None) -> str | None:
    """A connected environment's URLs are checked now (and again before each use)."""
    if url is None or not env["connected"]:
        return url
    return net.check_url(url)


def _destroy(vault: Vault, scope: Scope, name: str, actor: str) -> None:
    # The vault has no delete (the app role cannot delete secrets): the value is destroyed by
    # overwriting it with random bytes; nothing references it afterwards.
    vault.put(scope, name, pysecrets.token_urlsafe(32), actor)


def _lab_node(request: Request, store) -> dict | None:
    t = SettingsService(store.conn, request.app.state.environ).get(SplunkSettings, Scope(LAB))
    if not t.host:
        return None
    return {
        "id": "settings",
        "host": t.host,
        "management_url": f"https://{t.host}:{t.port}",  # nosemgrep  # shown, never fetched
        "roles": ["standalone"],
        "serves": [],
        "customer_id": None,
        "ds_node_id": None,
        "verify_tls": False,  # threat model R2: the sandbox certificate is not verified yet
        "ca_set": False,
        "receives": "direct",
        "last_check": None,
        "last_checked_at": None,
        "splunk_version": None,
        "version": 0,
        "virtual": True,
    }


def _receives(n: dict) -> str | None:
    """How the node gets a package (design 7.1): never, through its DS for HFs, or directly."""
    roles = set(n["roles"])
    if roles <= {"indexer", "cluster_manager"}:
        return "never"
    if n["ds_node_id"]:
        return "via_ds"
    return "direct"


def _node_out(n: dict) -> dict:
    return {
        "id": str(n["id"]),
        "host": n["host"],
        "management_url": n["management_url"],
        "roles": list(n["roles"]),
        "serves": list(n["serves"]),
        "customer_id": n["customer_id"],
        "ds_node_id": str(n["ds_node_id"]) if n["ds_node_id"] else None,
        "verify_tls": n["verify_tls"],
        "ca_set": bool(n["ca_secret_id"]),
        "receives": _receives(n),
        "last_check": n["last_check"],
        "last_checked_at": _iso(n["last_checked_at"]),
        "splunk_version": n["splunk_version"],
        "version": n["version"],
        "virtual": False,
    }


def _lab_health(request: Request, store) -> str:
    last = _last(store, "settings_test", "splunk")
    if last is None or last["detail"].get("config") != fingerprint(request, store, "splunk"):
        return "untested"
    return "ok" if last["outcome"] == "success" else "failing"


def _health(request: Request, store, e: dict, ns: list[dict], creds: list[dict]) -> tuple:
    problems: list[str] = []
    v = e["splunk_version"]
    if v:
        if problem := versions.unsupported(v):
            problems.append(problem)
        elif e["cim_version"] and (problem := versions.cim_problem(v, e["cim_version"])):
            problems.append(problem)
    if v and e["sandbox_id"]:
        sv = es.environment(store.conn, e["sandbox_id"])["splunk_version"]
        if sv and versions.mismatch(sv, v):
            blocking = (
                "; runs and deployments are blocked" if e["version_mismatch_blocking"] else ""
            )
            problems.append(f"Splunk {v} here, {sv} on the sandbox {e['sandbox_id']}{blocking}")
    for c in creds:
        left = es.days_left(c["expires_at"])
        if left is not None and left < 0:
            problems.append(f"The {c['kind']} of {c['host']} has expired.")
        elif left is not None and left <= es.EXPIRY_WARN_DAYS:
            problems.append(f"The {c['kind']} of {c['host']} expires in {left} days.")
    if not e["connected"]:
        return "offline", problems
    if e["id"] == LAB:
        health = _lab_health(request, store)
    else:
        checks = [n["last_check"] for n in ns if n["management_url"]]
        if any(c is not None and not c.get("ok") for c in checks):
            health = "failing"
        elif not checks or any(c is None for c in checks):
            health = "untested"
        else:
            health = "ok"
    if health == "ok" and problems:
        health = "warning"
    return health, problems


def _env_out(request: Request, store, e: dict, detail: bool = False) -> dict:
    lab = _lab_node(request, store) if e["id"] == LAB else None
    ns = es.nodes(store.conn, e["id"])
    creds = es.credentials(store.conn, e["id"])
    health, problems = _health(request, store, e, ns, creds)
    out = {
        "id": e["id"],
        "name": e["name"],
        "kind": e["kind"],
        "model": e["model"],
        "customer_id": e["customer_id"],
        "customers": list(e["customers"]),
        "sandbox_id": e["sandbox_id"],
        "delivery_mode": e["delivery_mode"],
        "connected": e["connected"],
        "splunk_version": e["splunk_version"],
        "cim_version": e["cim_version"],
        "index_pattern": e["index_pattern"],
        "version_mismatch_blocking": e["version_mismatch_blocking"],
        "health": health,
        "problems": problems,
        "node_count": len(ns) + (1 if lab else 0),
        "version": e["version"],
        "created_at": _iso(e["created_at"]),
        "updated_at": _iso(e["updated_at"]),
    }
    if detail:
        out["nodes"] = ([lab] if lab else []) + [_node_out(n) for n in ns]
        out["linked"] = [r["id"] for r in es.linked(store.conn, e["id"])]
    return out


def _one_env(request: Request, store, eid: str) -> dict:
    return _env_out(request, store, es.environment(store.conn, eid), detail=True)


def _customer_out(c: dict) -> dict:
    return {
        "id": c["id"],
        "name": c["name"],
        "sample_retention_days": c["sample_retention_days"],
        "environments": list(c["environments"]),
        "version": c["version"],
        "created_at": _iso(c["created_at"]),
        "updated_at": _iso(c["updated_at"]),
    }


def _refusing(fn, *args):
    """Run a read; a store refusal becomes its HTTP error (reads are not audited)."""
    try:
        return fn(*args)
    except es.Refused as e:
        raise HTTPException(e.status, e.message) from None


# --- customers -------------------------------------------------------------------------------


@router.get("/customers")
def list_customers(_: Viewer, store: StoreDep, limit: Limit = 500, after: str = "") -> dict:
    rows = es.customers(store.conn, after[:64], limit)
    return {
        "customers": [_customer_out(c) for c in rows],
        "next": rows[-1]["id"] if len(rows) == limit else None,
    }


@router.get("/customers/{cid}")
def get_customer(cid: CustomerPath, _: Viewer, store: StoreDep) -> dict:
    return _customer_out(_refusing(es.customer, store.conn, cid))


@router.post("/customers", status_code=201)
def create_customer(
    body: NewCustomer, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    with _write(request, store, who, "customer_create", customer=body.id):
        es.create_customer(store.conn, body.model_dump(), who.username)
    return _customer_out(es.customer(store.conn, body.id))


@router.put("/customers/{cid}")
def update_customer(
    cid: CustomerPath, body: CustomerUpdate, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    with _write(request, store, who, "customer_update", customer=cid):
        if body.id is not None and body.id != cid:
            raise HTTPException(422, "A customer's id cannot change.")
        es.update_customer(store.conn, cid, body.model_dump(), body.expected_version, who.username)
    return _customer_out(es.customer(store.conn, cid))


@router.delete("/customers/{cid}", status_code=204)
def delete_customer(
    cid: CustomerPath, who: AdminSession, request: Request, store: StoreDep
) -> Response:
    with _write(request, store, who, "customer_delete", customer=cid):
        es.delete_customer(store.conn, cid)
    return Response(status_code=204)


# --- environments ----------------------------------------------------------------------------


@router.get("/environments")
def list_environments(
    _: Viewer, request: Request, store: StoreDep, limit: Limit = 500, after: str = ""
) -> dict:
    rows = es.environments(store.conn, after[:64], limit)
    return {
        "environments": [_env_out(request, store, e) for e in rows],
        "next": rows[-1]["id"] if len(rows) == limit else None,
    }


@router.get("/environments/{eid}")
def get_environment(eid: EnvPath, _: Viewer, request: Request, store: StoreDep) -> dict:
    return _refusing(_one_env, request, store, eid)


def _clone(request: Request, store, src: str, dst: str, actor: str) -> list[str]:
    """Non-secret settings set exactly at `src` into `dst`. Never secrets, never the splunk
    group (a node's connection), never groups with their own routes."""
    svc = SettingsService(store.conn, request.app.state.environ)
    copied = []
    for name, cls in sorted(SettingsGroup.registry.items()):
        if name in DEDICATED or cls is SplunkSettings:
            continue
        values, _ = svc.stored(cls, Scope(src))
        keep = {
            k: v
            for k, v in values.items()
            if k not in cls.secret_fields() and "environment" in cls.meta(k)["scopes"]
        }
        if keep:
            svc.set(cls, Scope(dst), keep, actor, expected_version=0)
            copied.append(name)
    return copied


@router.post("/environments", status_code=201)
def create_environment(
    body: NewEnvironment, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    with _write(
        request, store, who, "environment_create", environment=body.id, kind=body.kind
    ) as detail:
        with store.conn.transaction():
            es.create_environment(store.conn, body.model_dump(exclude={"clone_from"}), who.username)
            if body.clone_from:
                es.environment(store.conn, body.clone_from)  # 404 for an unknown source
                detail |= {
                    "clone_from": body.clone_from,
                    "cloned": _clone(request, store, body.clone_from, body.id, who.username),
                }
    return _one_env(request, store, body.id)


@router.put("/environments/{eid}")
def update_environment(
    eid: EnvPath, body: EnvUpdate, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    with _write(request, store, who, "environment_update", environment=eid) as detail:
        if body.id is not None and body.id != eid:
            raise HTTPException(422, "An environment's id cannot change.")
        sent = body.model_fields_set - {"id", "expected_version"}
        values = body.model_dump(include=sent)
        for f in ("name", "delivery_mode", "connected", "version_mismatch_blocking"):
            if f in values and values[f] is None:
                raise HTTPException(422, f"invalid request: {f}")  # NOT NULL columns
        detail["fields"] = sorted(sent)
        es.update_environment(store.conn, eid, values, body.expected_version, who.username)
    return _one_env(request, store, eid)


@router.delete("/environments/{eid}", status_code=204)
def delete_environment(
    eid: EnvPath, who: AdminSession, request: Request, store: StoreDep
) -> Response:
    with _write(request, store, who, "environment_delete", environment=eid) as detail:
        with store.conn.transaction():
            es.delete_environment(store.conn, eid)
            found = es.secret_scopes(store.conn, eid)
            if found:
                vault = _vault(request, store)
                for scope, name in found:
                    _destroy(vault, scope, name, who.username)
            detail["secrets_destroyed"] = len(found)
    return Response(status_code=204)


# --- clients of a shared environment ---------------------------------------------------------


@router.put("/environments/{eid}/customers/{cid}")
def put_client(
    eid: EnvPath,
    cid: CustomerPath,
    body: ClientBody,
    who: AdminSession,
    request: Request,
    store: StoreDep,
) -> dict:
    with _write(
        request,
        store,
        who,
        "environment_client_set",
        environment=eid,
        customer=cid,
        exceptions=body.exceptions,
    ):
        es.set_env_customer(store.conn, eid, cid, list(dict.fromkeys(body.exceptions)))
    return indexes(eid, who, store, cid)


@router.delete("/environments/{eid}/customers/{cid}", status_code=204)
def delete_client(
    eid: EnvPath, cid: CustomerPath, who: AdminSession, request: Request, store: StoreDep
) -> Response:
    with _write(request, store, who, "environment_client_remove", environment=eid, customer=cid):
        es.remove_env_customer(store.conn, eid, cid)
    return Response(status_code=204)


@router.get("/environments/{eid}/indexes")
def indexes(
    eid: EnvPath,
    _: Viewer,
    store: StoreDep,
    customer: Annotated[str, Query(pattern=CUSTOMER_RE)],
) -> dict:
    env = _refusing(es.environment, store.conn, eid)
    return {
        "environment": eid,
        "customer": customer,
        "pattern": env["index_pattern"],
        "exceptions": es.env_customers(store.conn, eid).get(customer, []),
        "allowlist": _refusing(es.allowlist, store.conn, eid, customer),
    }


@router.get("/environments/{eid}/role-script")
def role_script(
    eid: EnvPath,
    _: Viewer,
    store: StoreDep,
    deploy: bool = False,
    indexes: Annotated[str | None, Query(max_length=4000)] = None,
) -> dict:
    """`indexes`: a comma list the read role may search. Default: none, or on a shared
    environment the union of every client's allowlist."""
    env = _refusing(es.environment, store.conn, eid)
    allow: list[str] = []
    if indexes is not None:
        allow = [i.strip() for i in indexes.split(",") if i.strip()]
        if len(allow) > 200:
            raise HTTPException(422, "at most 200 indexes")
    elif env["model"] == "msp_shared":
        for cid in es.env_customers(store.conn, eid):
            allow += es.allowlist(store.conn, eid, cid)
    try:
        script = service_accounts.role_script(eid, list(dict.fromkeys(allow)), deploy)
    except ValueError:  # names the entry; we answer without echoing it
        raise HTTPException(422, "indexes: each must be an index name or pattern") from None
    out = {"script": script}
    if not allow:
        out["warning"] = "the read role can search only _internal"
    return out


# --- nodes -----------------------------------------------------------------------------------


def _node_values(env: dict, body: NodeFields) -> dict:
    if "splunk_version" in body.model_fields_set and env["connected"]:
        raise HTTPException(422, "A connected node's Splunk version is read by its test.")
    v = body.model_dump(exclude={"ca_pem", "expected_version", "clear_ca", "splunk_version"})
    v["management_url"] = _url(env, body.management_url)
    v["roles"], v["serves"] = list(dict.fromkeys(v["roles"])), list(dict.fromkeys(v["serves"]))
    return v


def _store_ca(request: Request, store, eid: str, nid: str, pem: str, actor: str) -> None:
    n = es.node(store.conn, eid, nid)
    ref = _vault(request, store).put(es.node_scope(n), f"node.{nid}.ca", pem, actor)
    es.set_ca(store.conn, eid, nid, ref)


@router.post("/environments/{eid}/nodes", status_code=201)
def create_node(
    eid: EnvPath, body: NodeFields, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    with _write(
        request,
        store,
        who,
        "environment_node_create",
        environment=eid,
        host=body.host,
        roles=body.roles,
        verify_tls=body.verify_tls,
        ca=bool(body.ca_pem),
    ) as detail:
        env = es.environment(store.conn, eid)
        values = _node_values(env, body)
        with store.conn.transaction():
            nid = es.create_node(store.conn, eid, values)
            if "splunk_version" in body.model_fields_set:
                es.set_node_version(store.conn, eid, nid, body.splunk_version)
            if body.ca_pem:
                _store_ca(request, store, eid, nid, body.ca_pem, who.username)
        detail["node"] = nid
    return _node_out(es.node(store.conn, eid, nid))


@router.put("/environments/{eid}/nodes/{nid}")
def update_node(
    eid: EnvPath,
    nid: NodePath,
    body: NodeUpdate,
    who: AdminSession,
    request: Request,
    store: StoreDep,
) -> dict:
    with _write(
        request,
        store,
        who,
        "environment_node_update",
        environment=eid,
        node=nid,
        verify_tls=body.verify_tls,
    ) as detail:
        env = es.environment(store.conn, eid)
        es.node(store.conn, eid, nid)  # 404 before the URL is resolved
        values = _node_values(env, body)
        with store.conn.transaction():
            old = es.update_node(store.conn, eid, nid, values, body.expected_version)
            if "splunk_version" in body.model_fields_set:
                es.set_node_version(store.conn, eid, nid, body.splunk_version)
            detail["fields"] = sorted(
                f for f in es.NODE_FIELDS if str(values.get(f)) != str(old[f])
            )
            if body.ca_pem:
                _store_ca(request, store, eid, nid, body.ca_pem, who.username)
                detail["ca"] = "set"
            elif body.clear_ca and old["ca_secret_id"]:
                _destroy(_vault(request, store), es.node_scope(old), f"node.{nid}.ca", who.username)
                es.set_ca(store.conn, eid, nid, None)
                detail["ca"] = "cleared"
    return _node_out(es.node(store.conn, eid, nid))


@router.delete("/environments/{eid}/nodes/{nid}", status_code=204)
def delete_node(
    eid: EnvPath, nid: NodePath, who: AdminSession, request: Request, store: StoreDep
) -> Response:
    with _write(request, store, who, "environment_node_delete", environment=eid, node=nid):
        with store.conn.transaction():
            creds = es.credentials(store.conn, eid, nid)
            old = es.delete_node(store.conn, eid, nid)
            names = [es.secret_name(nid, c["kind"]) for c in creds]
            names += [f"node.{nid}.ca"] if old["ca_secret_id"] else []
            if names:
                vault = _vault(request, store)
                for name in names:
                    _destroy(vault, es.node_scope(old), name, who.username)
    return Response(status_code=204)


def _failed(step: str, detail: str, fix: str) -> dict:
    return {"ok": False, "steps": [{"name": step, "ok": False, "detail": detail, "fix": fix}]}


def _run_check(request: Request, store, n: dict) -> dict:
    """check_node with this node's own search token, opened only in this node's scope."""
    eid, nid = n["environment_id"], str(n["id"])
    cred = es.credential(store.conn, eid, nid, "search_token")
    if not n["management_url"]:
        result = _failed("url", "no management URL", "Set the node's management URL.")
    elif cred is None:
        result = _failed("token", "no search token", "Set this node's search token.")
    else:
        try:
            url = net.check_url(n["management_url"])
        except net.UnsafeUrl as e:
            result = _failed("url", f"refused: {str(e)[:200]}", "Fix the management URL.")
        else:
            vault, scope = _vault(request, store), es.node_scope(n)
            with ExitStack() as stack:
                ca = None
                if n["ca_secret_id"]:
                    ca = stack.enter_context(vault.use(n["ca_secret_id"], scope)).text()
                token = stack.enter_context(vault.use(cred["secret_id"], scope)).text()
                try:
                    check = connectivity.check_node(url, token, n["verify_tls"], ca, NEEDS)
                except Exception as e:  # noqa: BLE001 - a bug must not leak a token in a trace
                    log.warning("node test failed: %s", type(e).__name__)
                    check = None
                expires = connectivity._jwt_exp(token)
            if check is None:
                result = _failed("test", "the test failed", "See the engine log.")
            else:
                result = check.as_json()
                es.record_check(store.conn, eid, nid, result, check.splunk_version)
                if check.ok:
                    es.verified(store.conn, nid, "search_token", check.expires_at or expires)
                es.refresh_version(store.conn, eid)
                return {"node_id": nid, **result}
    es.record_check(store.conn, eid, nid, result, None)
    return {"node_id": nid, **result}


def _connected(env: dict) -> None:
    if env["id"] == LAB:
        raise HTTPException(409, "Test the sandbox lab on Settings → Sandbox Splunk.")
    if not env["connected"]:
        raise HTTPException(409, "This environment is handoff-only: Parsemaxxing does not connect.")


@router.post("/environments/{eid}/nodes/{nid}/test")
def test_node(
    eid: EnvPath, nid: NodePath, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    with _write(request, store, who, "environment_node_test", environment=eid, node=nid) as d:
        env = es.environment(store.conn, eid)
        n = es.node(store.conn, eid, nid)
        _connected(env)
        result = _run_check(request, store, n)
        d["ok"] = result["ok"]
    return result


@router.post("/environments/{eid}/test")
def test_environment(eid: EnvPath, who: AdminSession, request: Request, store: StoreDep) -> dict:
    with _write(request, store, who, "environment_test", environment=eid) as d:
        _connected(es.environment(store.conn, eid))
        deadline = time.monotonic() + ENV_TEST_BUDGET_S
        results, skipped = [], 0
        for n in es.nodes(store.conn, eid):
            if time.monotonic() > deadline:  # appsec P17-M1: one request never runs unbounded
                skipped += 1
                results.append(
                    {"node_id": str(n["id"])}
                    | _failed("test", "skipped: out of time", "Test this node on its own.")
                )
                continue
            results.append(_run_check(request, store, n))
        d["ok"] = all(r["ok"] for r in results)
        d["skipped"] = skipped
    return {"ok": d["ok"], "nodes": results}


# --- discovery -------------------------------------------------------------------------------


@router.post("/environments/{eid}/discover")
def discover(
    eid: EnvPath, body: DiscoverBody, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    """Proposals only: nothing is stored, the token included."""
    with _write(
        request, store, who, "environment_discover", environment=eid, verify_tls=body.verify_tls
    ) as d:
        _connected(es.environment(store.conn, eid))
        url = net.check_url(body.url)
        d["url"] = url
        try:
            found = topology.discover(url, body.token, body.verify_tls, body.ca_pem)
        except topology.DiscoveryError as e:  # written for a person, never a response body
            raise HTTPException(502, f"Discovery failed: {str(e)[:200]}") from None
        except Exception as e:  # noqa: BLE001 - never a trace that could hold the token
            log.warning("discovery failed: %s", type(e).__name__)
            raise HTTPException(502, "Discovery failed.") from None
        d["proposed"] = len(found)
    return {
        "proposals": [
            {
                "host": p.host,
                "management_url": p.management_url,
                "roles": p.roles,
                "source": p.source,
            }
            for p in found
        ]
    }


@router.post("/environments/{eid}/discover/confirm", status_code=201)
def confirm_discovery(
    eid: EnvPath, body: ConfirmBody, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    """The ticked proposals become nodes. The discovery token is stored only on the entry node
    (the URL it was entered for), never on the other nodes it found (appsec P17-H1): their
    tokens are set one by one."""
    with _write(
        request,
        store,
        who,
        "environment_discover_confirm",
        environment=eid,
        hosts=[n.host for n in body.nodes],
        verify_tls=[n.verify_tls for n in body.nodes],
    ) as d:
        env = es.environment(store.conn, eid)
        _connected(env)
        entry = net.check_url(body.entry_url)
        values = [_node_values(env, n) for n in body.nodes]
        expires = connectivity._jwt_exp(body.token)
        ids, token_on = [], None
        with store.conn.transaction():
            for v, n in zip(values, body.nodes, strict=True):
                nid = es.create_node(store.conn, eid, v)
                if n.ca_pem:
                    _store_ca(request, store, eid, nid, n.ca_pem, who.username)
                if v["management_url"] == entry and token_on is None:
                    row = es.node(store.conn, eid, nid)
                    name = es.secret_name(nid, "search_token")
                    vault = _vault(request, store)
                    ref = vault.put(es.node_scope(row), name, body.token, who.username)
                    es.put_credential(store.conn, nid, "search_token", ref, expires)
                    token_on = nid
                ids.append(nid)
        d["token_on"] = token_on
    return {"nodes": [_node_out(es.node(store.conn, eid, nid)) for nid in ids]}


# --- credentials -----------------------------------------------------------------------------


def _cred_out(nid: str, host: str, kind: str, c: dict | None, updated=None) -> dict:
    expires = c["expires_at"] if c else None
    return {
        "node_id": nid,
        "host": host,
        "kind": kind,
        "set": c is not None or updated is not None,
        "updated_at": _iso(c["updated_at"] if c else updated),
        "expires_at": _iso(expires),
        "days_left": es.days_left(expires),
        "last_verified_at": _iso(c["last_verified_at"] if c else None),
    }


def _lab_credentials(request: Request, store) -> list[dict]:
    """The sandbox lab's two tokens from the splunk settings group (no values)."""
    t = SettingsService(store.conn, request.app.state.environ).get(SplunkSettings, Scope(LAB))
    env, out = request.app.state.environ, []
    for kind, var, ref in (
        ("search_token", "SPLUNK_SEARCH_TOKEN", t.search_token),
        ("deploy_token", "SPLUNK_DEPLOY_TOKEN", t.deploy_token),
    ):
        info = {} if env.get(var) else _secret_info(store, ref, Scope(LAB))
        row = _cred_out("settings", t.host or "", kind, None, info.get("updated_at"))
        row["set"] = bool(env.get(var) or info)
        out.append(row)
    return out


@router.get("/environments/{eid}/credentials")
def list_credentials(eid: EnvPath, _: Viewer, request: Request, store: StoreDep) -> dict:
    _refusing(es.environment, store.conn, eid)
    out = _lab_credentials(request, store) if eid == LAB else []
    creds = {(str(c["node_id"]), c["kind"]): c for c in es.credentials(store.conn, eid)}
    for n in es.nodes(store.conn, eid):
        nid = str(n["id"])
        out += [_cred_out(nid, n["host"], k, creds.get((nid, k))) for k in es.CREDENTIAL_KINDS]
    return {"credentials": out}


@router.put("/environments/{eid}/nodes/{nid}/credentials/{kind}")
def put_credential(
    eid: EnvPath,
    nid: NodePath,
    kind: KindPath,
    body: SecretBody,
    who: AdminSession,
    request: Request,
    store: StoreDep,
) -> dict:
    with _write(request, store, who, "credential_set", environment=eid, node=nid, kind=kind):
        if eid == LAB:  # even a planted node row: lab's tokens live in its settings group
            raise HTTPException(409, LAB_TOKENS)
        with store.conn.transaction():
            n = es.node(store.conn, eid, nid, lock=True)
            ref = _vault(request, store).put(
                es.node_scope(n), es.secret_name(nid, kind), body.value, who.username
            )
            es.put_credential(store.conn, nid, kind, ref, connectivity._jwt_exp(body.value))
    return _cred_out(nid, n["host"], kind, es.credential(store.conn, eid, nid, kind))


@router.delete("/environments/{eid}/nodes/{nid}/credentials/{kind}", status_code=204)
def delete_credential(
    eid: EnvPath,
    nid: NodePath,
    kind: KindPath,
    who: AdminSession,
    request: Request,
    store: StoreDep,
) -> Response:
    with _write(request, store, who, "credential_delete", environment=eid, node=nid, kind=kind):
        if eid == LAB:  # even a planted node row: lab's tokens live in its settings group
            raise HTTPException(409, LAB_TOKENS)
        with store.conn.transaction():
            n = es.node(store.conn, eid, nid, lock=True)
            if es.credential(store.conn, eid, nid, kind) is None:
                raise HTTPException(404, "no such credential")
            _destroy(
                _vault(request, store), es.node_scope(n), es.secret_name(nid, kind), who.username
            )
            es.delete_credential(store.conn, nid, kind)
    return Response(status_code=204)
