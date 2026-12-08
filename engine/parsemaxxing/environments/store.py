"""Customers, environments, nodes and credentials in PostgreSQL (migration 011, design 7.1).

Rows only: no vault, no network, no audit (api/environments_api.py does those). Every lookup of
a node or credential takes its environment, so an id of another environment looks missing.
A credential's vault scope is always computed from its own node (`node_scope`), never taken
from a request. Rule violations raise `Refused(status, message)`; messages name fields and ids,
never a token.
"""

from datetime import UTC, datetime

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from parsemaxxing.config import V1_ENVIRONMENT
from parsemaxxing.environments import tenant, versions
from parsemaxxing.settings import Scope

ROLES = (
    "standalone",
    "search_head",
    "shc_deployer",
    "shc_member",
    "cluster_manager",
    "indexer",
    "heavy_forwarder",
    "deployment_server",
)
SERVES = ("universal_forwarders", "heavy_forwarders")
CLIENT_ROLES = {"heavy_forwarder", "deployment_server"}  # belong to one client when shared
CREDENTIAL_KINDS = ("search_token", "deploy_token")
EXPIRY_WARN_DAYS = 14
# shortcut: the worker's Splunk client is built for the v1 sandbox only, so a job on any other
# sandbox is refused (at upload and at claim) until the worker connects to the job's sandbox.
SANDBOX_ONLY = f"only the sandbox {V1_ENVIRONMENT} runs jobs in this version"
ENV_FIELDS = (
    "name",
    "kind",
    "model",
    "customer_id",
    "sandbox_id",
    "delivery_mode",
    "connected",
    "splunk_version",
    "cim_version",
    "index_pattern",
    "version_mismatch_blocking",
)
NODE_FIELDS = (
    "host",
    "management_url",
    "roles",
    "serves",
    "customer_id",
    "ds_node_id",
    "verify_tls",
)


def _columns(fields: tuple[str, ...]) -> sql.Composed:
    return sql.SQL(", ").join(map(sql.Identifier, fields))


def _sets(fields: tuple[str, ...]) -> sql.Composed:
    return sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(f)) for f in fields)


# Statements are psycopg.sql built from constant column lists; every value is bound (semgrep
# raw-query findings on their execute calls are marked nosemgrep).
INSERT_ENV = sql.SQL(
    "INSERT INTO environments (id, {}, created_by, updated_by) VALUES (%s, {}, %s, %s)"
).format(_columns(ENV_FIELDS), sql.SQL(", ").join(sql.Placeholder() * len(ENV_FIELDS)))
UPDATE_ENV = sql.SQL(
    "UPDATE environments SET {}, version = version + 1, updated_by = %s, updated_at = now()"
    " WHERE id = %s AND version = %s"
).format(_sets(ENV_FIELDS))
INSERT_NODE = sql.SQL("INSERT INTO nodes (environment_id, {}) VALUES (%s, {}) RETURNING id").format(
    _columns(NODE_FIELDS), sql.SQL(", ").join(sql.Placeholder() * len(NODE_FIELDS))
)
UPDATE_NODE = sql.SQL(
    "UPDATE nodes SET {}, version = version + 1, updated_at = now(),"
    " last_check = CASE WHEN %s THEN NULL ELSE last_check END"
    " WHERE environment_id = %s AND id = %s AND version = %s"
).format(_sets(NODE_FIELDS))
NODE = "SELECT * FROM nodes WHERE environment_id = %s AND id = %s"
NODE_LOCKED = NODE + " FOR UPDATE"


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _missing(what: str) -> Refused:
    return Refused(404, f"no such {what}")


# --- customers -------------------------------------------------------------------------------


def customers(conn: psycopg.Connection, after: str = "", limit: int = 500) -> list[dict]:
    return conn.execute(
        "SELECT c.*, ARRAY(SELECT e.id FROM environments e WHERE e.customer_id = c.id"
        " UNION SELECT ec.environment_id FROM environment_customers ec"
        " WHERE ec.customer_id = c.id ORDER BY 1) AS environments"
        " FROM customers c WHERE c.id > %s ORDER BY c.id LIMIT %s",
        (after, limit),
    ).fetchall()


def customer(conn: psycopg.Connection, cid: str) -> dict:
    row = conn.execute(
        "SELECT c.*, ARRAY(SELECT e.id FROM environments e WHERE e.customer_id = c.id"
        " UNION SELECT ec.environment_id FROM environment_customers ec"
        " WHERE ec.customer_id = c.id ORDER BY 1) AS environments"
        " FROM customers c WHERE c.id = %s",
        (cid,),
    ).fetchone()
    if row is None:
        raise _missing("customer")
    return row


def create_customer(conn: psycopg.Connection, values: dict, actor: str) -> None:
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO customers (id, name, sample_retention_days, created_by, updated_by)"
                " VALUES (%s, %s, %s, %s, %s)",
                (values["id"], values["name"], values["sample_retention_days"], actor, actor),
            )
    except psycopg.errors.UniqueViolation:
        raise Refused(409, "a customer with this id exists") from None


def update_customer(
    conn: psycopg.Connection, cid: str, values: dict, expected: int, actor: str
) -> None:
    customer(conn, cid)
    cur = conn.execute(
        "UPDATE customers SET name = %s, sample_retention_days = %s, version = version + 1,"
        " updated_by = %s, updated_at = now() WHERE id = %s AND version = %s",
        (values["name"], values["sample_retention_days"], actor, cid, expected),
    )
    if cur.rowcount != 1:
        raise Refused(409, "This customer changed meanwhile. Reload and try again.")


def delete_customer(conn: psycopg.Connection, cid: str) -> None:
    c = customer(conn, cid)
    if c["environments"]:
        raise Refused(409, f"Used by environments {', '.join(c['environments'])}.")
    if conn.execute("SELECT 1 FROM jobs WHERE customer_id = %s LIMIT 1", (cid,)).fetchone():
        raise Refused(409, "Jobs were run for this customer; it cannot be deleted.")
    try:
        with conn.transaction():
            conn.execute("DELETE FROM customers WHERE id = %s", (cid,))
    except psycopg.errors.ForeignKeyViolation:  # used meanwhile
        raise Refused(409, "This customer was just put to use. Reload and try again.") from None


# --- environments ----------------------------------------------------------------------------

ENV_SELECT = (
    "SELECT e.*, ARRAY(SELECT ec.customer_id FROM environment_customers ec"
    " WHERE ec.environment_id = e.id ORDER BY 1) AS customers FROM environments e"
)


ENV_ONE = ENV_SELECT + " WHERE e.id = %s"
ENV_LOCKED = ENV_ONE + " FOR UPDATE OF e"
ENV_PAGE = ENV_SELECT + " WHERE e.id > %s ORDER BY e.id LIMIT %s"


def environments(conn: psycopg.Connection, after: str = "", limit: int = 500) -> list[dict]:
    return conn.execute(ENV_PAGE, (after, limit)).fetchall()  # nosemgrep


def environment(conn: psycopg.Connection, eid: str, lock: bool = False) -> dict:
    row = conn.execute(ENV_LOCKED if lock else ENV_ONE, (eid,)).fetchone()
    if row is None:
        raise _missing("environment")
    return row


def linked(conn: psycopg.Connection, sandbox_id: str) -> list[dict]:
    """Production environments that test on this sandbox."""
    return conn.execute(
        "SELECT id, name FROM environments WHERE sandbox_id = %s ORDER BY id", (sandbox_id,)
    ).fetchall()


def _check_env(conn: psycopg.Connection, v: dict) -> None:
    """The kind and model rules (design 7.1); the table's CHECKs are the backstop."""
    if v["kind"] == "sandbox":
        extra = [f for f in ("model", "customer_id", "sandbox_id", "index_pattern") if v.get(f)]
        if extra:
            raise Refused(422, f"a sandbox has no {', '.join(extra)}")
        return
    if v.get("model") not in ("dedicated", "msp_shared"):
        raise Refused(422, "a production environment needs model dedicated or msp_shared")
    if not v.get("sandbox_id"):
        raise Refused(422, "a production environment needs its sandbox (sandbox_id)")
    sandbox = conn.execute(
        "SELECT kind FROM environments WHERE id = %s FOR SHARE", (v["sandbox_id"],)
    ).fetchone()
    if sandbox is None or sandbox["kind"] != "sandbox":
        raise Refused(422, "sandbox_id must name a sandbox environment")
    if v["model"] == "dedicated":
        if not v.get("customer_id"):
            raise Refused(422, "a dedicated environment needs its customer (customer_id)")
        if v.get("index_pattern"):
            raise Refused(422, "index_pattern is for shared environments only")
        if not conn.execute(
            "SELECT 1 FROM customers WHERE id = %s FOR SHARE", (v["customer_id"],)
        ).fetchone():
            raise Refused(422, "customer_id must name an existing customer")
    else:
        if v.get("customer_id"):
            raise Refused(422, "a shared environment has clients, not a customer_id")
        if not v.get("index_pattern"):
            raise Refused(422, "a shared environment needs its index_pattern (with <client>)")


def used_id(conn: psycopg.Connection, eid: str) -> bool:
    """Settings or vault rows exist for this scope name: a deleted environment's id is never
    reused, so a new environment never inherits another one's settings or secrets."""
    return bool(
        conn.execute(
            "SELECT 1 FROM settings_groups WHERE environment = %s UNION ALL"
            " SELECT 1 FROM secrets WHERE environment = %s LIMIT 1",
            (eid, eid),
        ).fetchone()
    )


RESERVED_IDS = ("new", "customers", "cim-library", "spec-bundles")  # UI routes under /environments


def create_environment(conn: psycopg.Connection, v: dict, actor: str) -> None:
    if v["id"] in RESERVED_IDS:
        raise Refused(422, f"The id {v['id']} is reserved. Choose another id.")
    with conn.transaction():
        _check_env(conn, v)
        if used_id(conn, v["id"]):
            raise Refused(409, "This id was used by a deleted environment. Choose another id.")
        try:
            with conn.transaction():
                conn.execute(  # nosemgrep
                    INSERT_ENV,
                    (v["id"], *(v.get(f) for f in ENV_FIELDS), actor, actor),
                )
        except psycopg.errors.UniqueViolation:
            raise Refused(409, "an environment with this id exists") from None


def update_environment(
    conn: psycopg.Connection, eid: str, v: dict, expected: int, actor: str
) -> None:
    with conn.transaction():
        old = environment(conn, eid, lock=True)
        for f in ("kind", "model"):
            if v.get(f, old[f]) != old[f]:
                raise Refused(422, f"An environment's {f} cannot change. Create a new one.")
        v = {**{f: old[f] for f in ENV_FIELDS}, **v}  # a partial body keeps the rest
        _check_env(conn, v)
        if v["index_pattern"] != old["index_pattern"]:
            _check_conflicts(conn, eid, v["index_pattern"], {})
        if v["sandbox_id"] != old["sandbox_id"] and eid == V1_ENVIRONMENT:
            raise Refused(422, "the sandbox lab has no sandbox")
        cur = conn.execute(  # nosemgrep
            UPDATE_ENV,
            (*(v.get(f) for f in ENV_FIELDS), actor, eid, expected),
        )
        if cur.rowcount != 1:
            raise Refused(409, "This environment changed meanwhile. Reload and try again.")


def delete_environment(conn: psycopg.Connection, eid: str) -> None:
    """Refused for lab, for a sandbox production environments use and for an environment
    jobs reference. The caller destroys the vault secrets in the same transaction."""
    environment(conn, eid, lock=True)
    if eid == V1_ENVIRONMENT:
        raise Refused(409, "The sandbox lab cannot be deleted.")
    if users := linked(conn, eid):
        names = ", ".join(r["id"] for r in users)
        raise Refused(409, f"Production environments {names} test on this sandbox.")
    if conn.execute("SELECT 1 FROM jobs WHERE sandbox_id = %s LIMIT 1", (eid,)).fetchone():
        raise Refused(409, "Jobs ran on this sandbox; it cannot be deleted.")
    conn.execute("DELETE FROM environments WHERE id = %s", (eid,))


def secret_scopes(conn: psycopg.Connection, eid: str) -> list[tuple[Scope, str]]:
    """Every vault secret of this environment and its clients: (scope, name)."""
    rows = conn.execute(
        "SELECT client, name FROM secrets WHERE environment = %s ORDER BY client, name", (eid,)
    ).fetchall()
    return [(Scope(eid, r["client"]), r["name"]) for r in rows]


# --- clients of a shared environment ---------------------------------------------------------


def env_customers(conn: psycopg.Connection, eid: str) -> dict[str, list[str]]:
    rows = conn.execute(
        "SELECT customer_id, exceptions FROM environment_customers WHERE environment_id = %s"
        " ORDER BY customer_id",
        (eid,),
    ).fetchall()
    return {r["customer_id"]: list(r["exceptions"]) for r in rows}


def _check_conflicts(
    conn: psycopg.Connection, eid: str, pattern: str | None, change: dict[str, list[str]]
) -> None:
    if not pattern:
        return
    exceptions = env_customers(conn, eid) | change
    try:
        found = tenant.conflicts(pattern, sorted(exceptions), exceptions)
    except ValueError as e:  # our own validator's text: names the entry, never a secret
        raise Refused(422, str(e)) from None
    if found:
        raise Refused(422, f"Indexes would belong to two clients: {_short(found)}")


def _short(found: list[dict]) -> str:
    out = [f"{' and '.join(c['customers'])} ({' / '.join(c['entries'])})" for c in found]
    return "; ".join(out[:5]) + (f" (and {len(out) - 5} more)" if len(out) > 5 else "")


def set_env_customer(conn: psycopg.Connection, eid: str, cid: str, exceptions: list[str]) -> None:
    with conn.transaction():
        env = environment(conn, eid, lock=True)
        if env["model"] != "msp_shared":
            raise Refused(409, "Only a shared environment has clients.")
        if not conn.execute("SELECT 1 FROM customers WHERE id = %s FOR SHARE", (cid,)).fetchone():
            raise _missing("customer")
        _check_conflicts(conn, eid, env["index_pattern"], {cid: exceptions})
        conn.execute(
            "INSERT INTO environment_customers (environment_id, customer_id, exceptions)"
            " VALUES (%s, %s, %s) ON CONFLICT (environment_id, customer_id)"
            " DO UPDATE SET exceptions = EXCLUDED.exceptions, updated_at = now()",
            (eid, cid, exceptions),
        )


def remove_env_customer(conn: psycopg.Connection, eid: str, cid: str) -> None:
    with conn.transaction():
        environment(conn, eid, lock=True)
        if cid not in env_customers(conn, eid):
            raise _missing("client in this environment")
        if conn.execute(
            "SELECT 1 FROM nodes WHERE environment_id = %s AND customer_id = %s LIMIT 1",
            (eid, cid),
        ).fetchone():
            raise Refused(409, "This client still has nodes here. Remove them first.")
        conn.execute(
            "DELETE FROM environment_customers WHERE environment_id = %s AND customer_id = %s",
            (eid, cid),
        )


def allowlist(conn: psycopg.Connection, eid: str, cid: str) -> list[str]:
    env = environment(conn, eid)
    clients = env_customers(conn, eid)
    if env["model"] != "msp_shared" or cid not in clients:
        raise _missing("client in this environment")
    return tenant.allowlist(env["index_pattern"], cid, clients[cid])


# --- nodes -----------------------------------------------------------------------------------


def nodes(conn: psycopg.Connection, eid: str) -> list[dict]:
    return conn.execute(
        "SELECT * FROM nodes WHERE environment_id = %s ORDER BY host", (eid,)
    ).fetchall()


def node(conn: psycopg.Connection, eid: str, nid: str, lock: bool = False) -> dict:
    row = conn.execute(NODE_LOCKED if lock else NODE, (eid, nid)).fetchone()
    if row is None:  # another environment's node looks missing
        raise _missing("node")
    return row


def node_scope(n: dict) -> Scope:
    """The only scope a node's secrets live in and are opened with."""
    return Scope(n["environment_id"], n["customer_id"] or "")


def _check_node(conn: psycopg.Connection, env: dict, v: dict, nid: str | None) -> None:
    if env["id"] == V1_ENVIRONMENT:
        raise Refused(409, "The sandbox lab's connection is set on Settings → Sandbox Splunk.")
    roles = set(v["roles"])
    if not roles or roles - set(ROLES):
        raise Refused(422, f"roles must be a non-empty subset of {', '.join(ROLES)}")
    if set(v["serves"]) - set(SERVES) or (v["serves"] and "deployment_server" not in roles):
        raise Refused(422, "serves is for a deployment_server only")
    shared = env["model"] == "msp_shared"
    if v.get("customer_id"):
        if not shared or v["customer_id"] not in env["customers"]:
            raise Refused(422, "customer_id must be a client of this shared environment")
        if not roles & CLIENT_ROLES:
            raise Refused(422, "only heavy forwarders and deployment servers belong to a client")
    elif shared and roles & CLIENT_ROLES:
        raise Refused(422, "in a shared environment every HF and DS belongs to one client")
    if ds := v.get("ds_node_id"):
        if ds == nid:
            raise Refused(422, "a node cannot be its own deployment server")
        if "heavy_forwarder" not in roles:
            raise Refused(422, "ds_node_id is for a heavy forwarder")
        d = conn.execute(
            "SELECT roles, serves, customer_id FROM nodes WHERE environment_id = %s AND id = %s"
            " FOR SHARE",
            (env["id"], ds),
        ).fetchone()
        if d is None or "heavy_forwarders" not in d["serves"]:
            raise Refused(422, "ds_node_id must be a deployment server for HFs here")
        if shared and d["customer_id"] != v.get("customer_id"):
            raise Refused(422, "the deployment server must belong to the same client")


def create_node(conn: psycopg.Connection, eid: str, v: dict) -> str:
    with conn.transaction():
        env = environment(conn, eid, lock=True)
        _check_node(conn, env, v, None)
        try:
            with conn.transaction():
                row = conn.execute(  # nosemgrep
                    INSERT_NODE,
                    (eid, *(v.get(f) for f in NODE_FIELDS)),
                ).fetchone()
        except psycopg.errors.UniqueViolation:
            raise Refused(409, f"a node with host {v['host']} exists here") from None
    return str(row["id"])


def update_node(conn: psycopg.Connection, eid: str, nid: str, v: dict, expected: int) -> dict:
    """Returns the old row. A node with credentials keeps its URL and client: a stored token
    is never sent to a new endpoint nor moved to another scope (re-enter it instead)."""
    with conn.transaction():
        env = environment(conn, eid, lock=True)
        old = node(conn, eid, nid, lock=True)
        _check_node(conn, env, v, nid)
        moved = [
            f for f in ("management_url", "customer_id") if (v.get(f) or None) != (old[f] or None)
        ]
        if moved and credentials(conn, eid, nid):
            raise Refused(
                409,
                f"Remove this node's tokens before changing {', '.join(moved)}, then set"
                " them again.",
            )
        if "customer_id" in moved and old["ca_secret_id"]:  # its secret lives in the old scope
            raise Refused(
                409, "Clear this node's CA bundle before changing customer_id, then set it again."
            )
        if "heavy_forwarders" in old["serves"] and "heavy_forwarders" not in v["serves"]:
            _no_ds_clients(conn, eid, nid)
        try:
            with conn.transaction():
                cur = conn.execute(  # nosemgrep
                    UPDATE_NODE,
                    (*(v.get(f) for f in NODE_FIELDS), bool(moved), eid, nid, expected),
                )
        except psycopg.errors.UniqueViolation:
            raise Refused(409, f"a node with host {v['host']} exists here") from None
        if cur.rowcount != 1:
            raise Refused(409, "This node changed meanwhile. Reload and try again.")
    return old


def _no_ds_clients(conn: psycopg.Connection, eid: str, nid: str) -> None:
    if conn.execute(
        "SELECT 1 FROM nodes WHERE environment_id = %s AND ds_node_id = %s LIMIT 1", (eid, nid)
    ).fetchone():
        raise Refused(409, "Heavy forwarders receive packages through this node. Move them first.")


def delete_node(conn: psycopg.Connection, eid: str, nid: str) -> dict:
    """Deletes the row (credential rows cascade); returns it so the caller destroys its
    secrets in the same transaction."""
    old = node(conn, eid, nid, lock=True)
    _no_ds_clients(conn, eid, nid)
    conn.execute("DELETE FROM nodes WHERE environment_id = %s AND id = %s", (eid, nid))
    return old


def set_node_version(conn: psycopg.Connection, eid: str, nid: str, version: str | None) -> None:
    """Handoff-only environments: the admin enters each node's Splunk version."""
    conn.execute(
        "UPDATE nodes SET splunk_version = %s WHERE environment_id = %s AND id = %s",
        (version, eid, nid),
    )


def set_ca(conn: psycopg.Connection, eid: str, nid: str, secret_id: str | None) -> None:
    conn.execute(
        "UPDATE nodes SET ca_secret_id = %s WHERE environment_id = %s AND id = %s",
        (secret_id, eid, nid),
    )


def record_check(
    conn: psycopg.Connection, eid: str, nid: str, check: dict, splunk_version: str | None
) -> None:
    conn.execute(
        "UPDATE nodes SET last_check = %s, last_checked_at = now(),"
        " splunk_version = coalesce(%s, splunk_version) WHERE environment_id = %s AND id = %s",
        (Jsonb(check), splunk_version, eid, nid),
    )


def refresh_version(conn: psycopg.Connection, eid: str) -> None:
    """A connected environment's Splunk version is its lowest tested node's."""
    found = [
        r["splunk_version"]
        for r in conn.execute(
            "SELECT splunk_version FROM nodes WHERE environment_id = %s"
            " AND splunk_version IS NOT NULL",
            (eid,),
        )
    ]
    parsed = [(versions.parse(v), v) for v in found if _parses(v)]
    if parsed:
        conn.execute(
            "UPDATE environments SET splunk_version = %s, updated_at = now()"
            " WHERE id = %s AND connected",
            (min(parsed)[1], eid),
        )


def _parses(v: str) -> bool:
    try:
        versions.parse(v)
    except (ValueError, TypeError):
        return False
    return True


# --- credentials -----------------------------------------------------------------------------


def credentials(conn: psycopg.Connection, eid: str, nid: str | None = None) -> list[dict]:
    return conn.execute(
        "SELECT c.*, n.host, n.environment_id, n.customer_id FROM credentials c"
        " JOIN nodes n ON n.id = c.node_id WHERE n.environment_id = %s"
        " AND (%s::uuid IS NULL OR n.id = %s::uuid) ORDER BY n.host, c.kind",
        (eid, nid, nid),
    ).fetchall()


def credential(conn: psycopg.Connection, eid: str, nid: str, kind: str) -> dict | None:
    return next((c for c in credentials(conn, eid, nid) if c["kind"] == kind), None)


def put_credential(
    conn: psycopg.Connection, nid: str, kind: str, secret_id: str, expires: datetime | None
) -> None:
    conn.execute(
        "INSERT INTO credentials (node_id, kind, secret_id, expires_at) VALUES (%s, %s, %s, %s)"
        " ON CONFLICT (node_id, kind) DO UPDATE SET secret_id = EXCLUDED.secret_id,"
        " expires_at = EXCLUDED.expires_at, last_verified_at = NULL, updated_at = now()",
        (nid, kind, secret_id, expires),
    )


def delete_credential(conn: psycopg.Connection, nid: str, kind: str) -> None:
    conn.execute("DELETE FROM credentials WHERE node_id = %s AND kind = %s", (nid, kind))


def verified(conn: psycopg.Connection, nid: str, kind: str, expires: datetime | None) -> None:
    conn.execute(
        "UPDATE credentials SET last_verified_at = now(),"
        " expires_at = coalesce(%s, expires_at) WHERE node_id = %s AND kind = %s",
        (expires, nid, kind),
    )


def secret_name(nid: str, kind: str) -> str:
    return f"node.{nid}.{kind}"


def days_left(expires: datetime | None, now: datetime | None = None) -> int | None:
    if expires is None:
        return None
    return (expires - (now or datetime.now(UTC))).days


# --- jobs ------------------------------------------------------------------------------------


def job_scopes(conn: psycopg.Connection, sandbox: str, customer: str | None) -> list[Scope]:
    """Every scope whose data policy governs a job: the platform, its sandbox and, for a
    customer, each environment the customer is in (and its client scope in a shared one)."""
    scopes = [Scope(), Scope(sandbox)]
    if customer:
        rows = conn.execute(
            "SELECT id, false AS shared FROM environments WHERE customer_id = %s"
            " UNION SELECT environment_id, true FROM environment_customers"
            " WHERE customer_id = %s ORDER BY 1",
            (customer, customer),
        ).fetchall()
        for r in rows:
            scopes.append(Scope(r["id"]))
            if r["shared"]:
                scopes.append(Scope(r["id"], customer))
    return list(dict.fromkeys(scopes))
