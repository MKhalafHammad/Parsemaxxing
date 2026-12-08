"""Phase 17 environments API against real PostgreSQL: customers, environments, shared-environment
clients, nodes, write-only credentials, connection tests, discovery, the job's scopes for egress
and the settings scopes. Splunk is never contacted: check_node and discover are faked, and
check_url is faked to skip DNS except where the SSRF refusal itself is tested."""

import base64
import dataclasses
import json
import logging
import os
import time

import pytest
from conftest import FIXTURES, api_client, settings, sign_in

from parsemaxxing.api import app as api
from parsemaxxing.api import environments_api as env_api
from parsemaxxing.environments import connectivity, topology
from parsemaxxing.environments.net import check_url as real_check_url
from parsemaxxing.orchestrator import providers
from parsemaxxing.secrets import Kek, Vault
from parsemaxxing.settings import (
    PLATFORM,
    DataPolicySettings,
    RunSettings,
    Scope,
    SettingsService,
)

SAMPLE = (FIXTURES / "acme_fw.log").read_bytes()
KEK = Kek(os.urandom(32))


def jwt(days: float = 5, tag: str = "A") -> str:
    """A synthetic Splunk-style JWT: only `exp` is read, never verified."""
    claims = {"exp": int(time.time() + days * 86400), "sub": "parsemaxxing_read"}
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzUxMiJ9.{body}.synthetic-signature-{tag}"  # gitleaks:allow


TOKEN_A = jwt(tag="ENVA")
TOKEN_B = jwt(tag="ENVB")


@pytest.fixture
def app(pg, pg_dsn, tmp_path):
    s = dataclasses.replace(settings(tmp_path), runs_dir=tmp_path / "runs")
    return api.create_app(s, dsn=pg_dsn, migrate=True, kek=KEK)


@pytest.fixture
def client(app, pg):
    with api_client(app) as c:
        sign_in(c, pg.conn, "admin1")
        yield c


@pytest.fixture
def viewer(app, pg):
    with api_client(app) as c:
        sign_in(c, pg.conn, "viewer1", "viewer")
        yield c


@pytest.fixture
def calls(monkeypatch):
    """Fake network: check_url accepts any https URL without DNS; check_node records what it
    was given and passes."""
    got: list[dict] = []
    monkeypatch.setattr(env_api.net, "check_url", lambda url: url)

    def check_node(url, token, verify_tls, ca_pem, needs):
        got.append({"url": url, "token": token, "verify_tls": verify_tls, "ca": ca_pem})
        return connectivity.NodeCheck(
            ok=True,
            steps=[{"name": "auth", "ok": True, "detail": "ok", "fix": ""}],
            splunk_version="10.4.1",
        )

    monkeypatch.setattr(env_api.connectivity, "check_node", check_node)
    return got


def customer(client, cid="acme", **kw):
    r = client.post("/customers", json={"id": cid, "name": cid.title(), **kw})
    assert r.status_code == 201, r.text
    return r.json()


def env(client, eid, kind="production", **kw):
    body = {"id": eid, "name": eid, "kind": kind, **kw}
    if kind == "production":
        body.setdefault("sandbox_id", "lab")
    r = client.post("/environments", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def dedicated(client, eid="acme-prod", cid="acme", **kw):
    if client.get(f"/customers/{cid}").status_code == 404:
        customer(client, cid)
    return env(client, eid, model="dedicated", customer_id=cid, **kw)


def node(client, eid, host="sh1.example.com", roles=("search_head",), **kw):
    body = {"host": host, "management_url": f"https://{host}:8089", "roles": list(roles), **kw}
    r = client.post(f"/environments/{eid}/nodes", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def set_token(client, eid, nid, value, kind="search_token"):
    return client.put(f"/environments/{eid}/nodes/{nid}/credentials/{kind}", json={"value": value})


def message(r) -> str:
    return r.json()["error"]["message"]


def events(pg, event):
    return pg.conn.execute(
        "SELECT outcome, detail FROM auth_events WHERE event = %s ORDER BY id", (event,)
    ).fetchall()


# --- customers -------------------------------------------------------------------------------


def test_customer_crud_versions_and_bounds(client, viewer, pg):
    c = customer(client, sample_retention_days=7)
    assert c == c | {"id": "acme", "sample_retention_days": 7, "environments": [], "version": 1}
    assert client.post("/customers", json={"id": "acme", "name": "x"}).status_code == 409
    assert client.post("/customers", json={"id": "-x", "name": "x"}).status_code == 422
    too_long = {"id": "globex", "name": "G", "sample_retention_days": 31}
    assert client.post("/customers", json=too_long).status_code == 422  # never over 30 days
    extra = {"id": "globex", "name": "G", "colour": "red"}
    assert client.post("/customers", json=extra).status_code == 422  # extra="forbid"
    up = {"name": "Acme Corp", "sample_retention_days": 0, "expected_version": 1}
    r = client.put("/customers/acme", json=up)
    assert r.status_code == 200 and r.json()["version"] == 2
    assert client.put("/customers/acme", json=up).status_code == 409  # replayed: stale version
    assert client.put("/customers/acme", json=up | {"id": "other"}).status_code == 422
    assert viewer.get("/customers").json()["customers"][0]["name"] == "Acme Corp"
    assert viewer.post("/customers", json={"id": "v", "name": "v"}).status_code == 403
    assert [e["outcome"] for e in events(pg, "customer_update")] == [
        "success",
        "failure",
        "failure",
    ]


def test_a_customer_in_use_cannot_be_deleted(client, pg):
    dedicated(client)
    r = client.delete("/customers/acme")
    assert r.status_code == 409 and "acme-prod" in message(r)
    customer(client, "globex")
    assert client.delete("/customers/globex").status_code == 204
    assert client.delete("/customers/globex").status_code == 404  # replay


def test_customer_list_pages(client):
    for cid in ("aa", "bb", "cc"):
        customer(client, cid)
    first = client.get("/customers?limit=2").json()
    assert [c["id"] for c in first["customers"]] == ["aa", "bb"] and first["next"] == "bb"
    rest = client.get("/customers?limit=2&after=bb").json()
    assert [c["id"] for c in rest["customers"]] == ["cc"] and rest["next"] is None
    assert client.get("/customers?limit=501").status_code == 422


# --- environments ----------------------------------------------------------------------------


def test_lab_is_a_sandbox_row_with_a_virtual_node(client, pg):
    SettingsService(pg.conn, {}).set(
        svc_splunk(), Scope("lab"), {"host": "splunk.example.com"}, "t"
    )
    envs = client.get("/environments").json()["environments"]
    lab = next(e for e in envs if e["id"] == "lab")
    assert lab["kind"] == "sandbox" and lab["health"] == "untested"
    one = client.get("/environments/lab").json()
    assert [n["id"] for n in one["nodes"]] == ["settings"] and one["nodes"][0]["virtual"]
    assert one["linked"] == []
    nodes = client.post("/environments/lab/nodes", json={"host": "h", "roles": ["standalone"]})
    assert nodes.status_code == 409  # lab's connection is on Settings → Sandbox Splunk
    assert client.delete("/environments/lab").status_code == 409


def test_kind_and_model_rules(client):
    customer(client)
    bad = [
        ({"kind": "production", "model": "dedicated", "customer_id": "acme"}, "sandbox"),
        ({"kind": "production", "sandbox_id": "lab", "customer_id": "acme"}, "model"),
        ({"kind": "production", "sandbox_id": "lab", "model": "dedicated"}, "customer"),
        ({"kind": "production", "sandbox_id": "lab", "model": "msp_shared"}, "index_pattern"),
        ({"kind": "sandbox", "model": "dedicated", "customer_id": "acme"}, "no model"),
        (
            {
                "kind": "production",
                "sandbox_id": "nope",
                "model": "dedicated",
                "customer_id": "acme",
            },
            "sandbox",
        ),
        (
            {
                "kind": "production",
                "sandbox_id": "lab",
                "model": "dedicated",
                "customer_id": "nobody",
            },
            "customer",
        ),
    ]
    for body, says in bad:
        r = client.post("/environments", json={"id": "x1", "name": "x", **body})
        assert r.status_code == 422 and says in message(r), (body, r.text)
    p = dedicated(client)
    # a production environment is never another one's sandbox
    r = client.post(
        "/environments",
        json={
            "id": "x2",
            "name": "x",
            "kind": "production",
            "sandbox_id": p["id"],
            "model": "dedicated",
            "customer_id": "acme",
        },
    )
    assert r.status_code == 422 and "sandbox" in message(r)
    bad_pattern = {
        "id": "x3",
        "name": "x",
        "kind": "production",
        "sandbox_id": "lab",
        "model": "msp_shared",
        "index_pattern": "cus_*",
    }
    assert client.post("/environments", json=bad_pattern).status_code == 422  # no <client>


def test_partial_updates_and_reserved_ids(client, pg):
    dedicated(client)
    env(client, "sbx-2", kind="sandbox")
    r = client.put(
        "/environments/acme-prod",
        json={"sandbox_id": "sbx-2", "version_mismatch_blocking": True, "expected_version": 1},
    )
    assert r.status_code == 200, r.text
    e = r.json()
    assert (e["sandbox_id"], e["version_mismatch_blocking"], e["customer_id"], e["name"]) == (
        "sbx-2",
        True,
        "acme",
        "acme-prod",
    )  # the rest kept
    r = client.put("/environments/acme-prod", json={"name": None, "expected_version": 2})
    assert r.status_code == 422
    r = client.put("/environments/acme-prod", json={"sandbox_id": None, "expected_version": 2})
    assert r.status_code == 422 and "sandbox" in message(r)  # rules hold on the merged row
    for reserved in ("new", "customers"):
        r = client.post("/environments", json={"id": reserved, "name": "x", "kind": "sandbox"})
        assert r.status_code == 422 and "reserved" in message(r)


def test_handoff_only_nodes_take_a_version_by_hand(client, pg, calls):
    dedicated(client, connected=False)
    n = node(client, "acme-prod", management_url=None, splunk_version="10.4.2")
    assert n["splunk_version"] == "10.4.2"
    customer(client, "globex")
    env(client, "globex-prod", model="dedicated", customer_id="globex")
    r = client.post(
        "/environments/globex-prod/nodes",
        json={"host": "sh1", "roles": ["search_head"], "splunk_version": "10.4.2"},
    )
    assert r.status_code == 422 and "read by its test" in message(r)


def test_update_versions_and_immutable_kind(client, pg):
    dedicated(client)
    body = {
        "name": "Acme production",
        "customer_id": "acme",
        "sandbox_id": "lab",
        "splunk_version": "10.4.1",
        "cim_version": "6.3.0",
        "expected_version": 1,
    }
    r = client.put("/environments/acme-prod", json=body)
    assert (
        r.status_code == 200 and r.json()["version"] == 2 and r.json()["name"] == "Acme production"
    )
    assert client.put("/environments/acme-prod", json=body).status_code == 409  # replay
    r = client.put(
        "/environments/acme-prod", json=body | {"expected_version": 2, "kind": "sandbox"}
    )
    assert r.status_code == 422 and "cannot change" in message(r)
    r = client.put("/environments/acme-prod", json=body | {"expected_version": 2, "id": "other"})
    assert r.status_code == 422
    assert client.put("/environments/nowhere", json=body).status_code == 404


def test_health_problems_offline_and_linked(client, pg):
    customer(client)
    sbx = env(client, "sbx-2", kind="sandbox", splunk_version="10.6.0")
    assert sbx["model"] is None and sbx["health"] == "untested"
    p = env(
        client,
        "acme-old",
        model="dedicated",
        customer_id="acme",
        sandbox_id="sbx-2",
        connected=False,
        splunk_version="9.4.2",
    )
    assert p["health"] == "offline"
    assert any("9.4.2 is not supported" in x for x in p["problems"])
    q = env(
        client,
        "acme-new",
        model="dedicated",
        customer_id="acme",
        sandbox_id="sbx-2",
        connected=False,
        splunk_version="10.4.0",
        cim_version="5.0.0",
        version_mismatch_blocking=True,
    )
    assert any("below the minimum 6.3.0" in x for x in q["problems"])
    assert any(
        "10.6.0 on the sandbox sbx-2; runs and deployments are blocked" in x for x in q["problems"]
    )
    linked = client.get("/environments/sbx-2").json()["linked"]
    assert linked == ["acme-new", "acme-old"]
    r = client.delete("/environments/sbx-2")
    assert r.status_code == 409 and "acme-new" in message(r)


def test_delete_destroys_secrets_and_the_id_is_never_reused(client, pg, calls):
    dedicated(client)
    n = node(client, "acme-prod")
    assert set_token(client, "acme-prod", n["id"], TOKEN_A).status_code == 200
    ref = pg.conn.execute("SELECT secret_id FROM credentials").fetchone()["secret_id"]
    assert client.delete("/environments/acme-prod").status_code == 204
    with Vault(pg.conn, KEK).use(ref, Scope("acme-prod")) as p:
        assert p.text() != TOKEN_A  # overwritten with random bytes
    assert pg.conn.execute("SELECT count(*) AS n FROM nodes").fetchone()["n"] == 0
    assert client.delete("/environments/acme-prod").status_code == 404  # replay
    assert events(pg, "environment_delete")[0]["detail"]["secrets_destroyed"] == 1
    r = client.post("/environments", json={"id": "acme-prod", "name": "again", "kind": "sandbox"})
    assert r.status_code == 409 and "used by a deleted environment" in message(r)


def test_a_sandbox_jobs_ran_on_cannot_be_deleted(client, pg):
    env(client, "sbx-2", kind="sandbox")
    pg.enqueue("sbxjob01", "k:1", "1" * 64, "/x", {}, sandbox_id="sbx-2")
    r = client.delete("/environments/sbx-2")
    assert r.status_code == 409 and "Jobs" in message(r)


def test_clone_copies_non_secret_settings_only(client, pg):
    svc = SettingsService(pg.conn, {})
    svc.set(DataPolicySettings, Scope("lab"), {"hosted_models_allowed": True}, "t")
    svc.set(RunSettings, Scope("lab"), {}, "t")
    customer(client)
    r = client.post(
        "/environments",
        json={
            "id": "acme-prod",
            "name": "p",
            "kind": "production",
            "sandbox_id": "lab",
            "model": "dedicated",
            "customer_id": "acme",
            "clone_from": "lab",
        },
    )
    assert r.status_code == 201, r.text
    assert svc.stored(DataPolicySettings, Scope("acme-prod"))[0] == {"hosted_models_allowed": True}
    assert svc.stored(svc_splunk(), Scope("acme-prod")) == ({}, 0)  # the connection never copied
    assert "data_policy" in events(pg, "environment_create")[0]["detail"]["cloned"]
    r = client.post(
        "/environments", json={"id": "x9", "name": "x", "kind": "sandbox", "clone_from": "nowhere"}
    )
    assert r.status_code == 404
    assert client.get("/environments/x9").status_code == 404  # rolled back


def svc_splunk():
    from parsemaxxing.settings import SplunkSettings

    return SplunkSettings


# --- shared environments ---------------------------------------------------------------------


def shared(client):
    customer(client, "acme")
    customer(client, "globex")
    env(client, "msp1", model="msp_shared", index_pattern="cus_<client>_*")
    assert client.put("/environments/msp1/customers/acme", json={}).status_code == 200
    r = client.put("/environments/msp1/customers/globex", json={"exceptions": ["globex_fw"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_clients_allowlists_and_conflicts(client, pg):
    got = shared(client)
    assert got["allowlist"] == ["cus_globex_*", "globex_fw"]
    r = client.put("/environments/msp1/customers/globex", json={"exceptions": ["cus_acme_fw"]})
    assert r.status_code == 422 and "acme and globex" in message(r)
    assert client.get("/environments/msp1/indexes?customer=globex").json()["exceptions"] == [
        "globex_fw"  # unchanged
    ]
    assert client.get("/environments/msp1/indexes?customer=initech").status_code == 404
    bad = client.put("/environments/msp1/customers/acme", json={"exceptions": ["../x"]})
    assert bad.status_code == 422
    dedicated(client, "acme-prod")
    r = client.put("/environments/acme-prod/customers/acme", json={})
    assert r.status_code == 409  # only a shared environment has clients
    envs = client.get("/environments/msp1").json()
    assert envs["customers"] == ["acme", "globex"]
    script = client.get("/environments/msp1/role-script?deploy=true").json()["script"]
    assert "cus_acme_*" in script and "globex_fw" in script and "parsemaxxing_deploy" in script


def test_shared_nodes_belong_to_one_client(client, pg, calls):
    shared(client)
    r = client.post("/environments/msp1/nodes", json={"host": "hf1", "roles": ["heavy_forwarder"]})
    assert r.status_code == 422 and "belongs to one client" in message(r)
    ds = node(
        client,
        "msp1",
        "ds-hf",
        ["deployment_server"],
        customer_id="acme",
        serves=["heavy_forwarders"],
    )
    hf = node(client, "msp1", "hf1", ["heavy_forwarder"], customer_id="acme", ds_node_id=ds["id"])
    assert hf["receives"] == "via_ds" and ds["receives"] == "direct"
    r = client.post(
        "/environments/msp1/nodes",
        json={
            "host": "hf2",
            "roles": ["heavy_forwarder"],
            "customer_id": "globex",
            "ds_node_id": ds["id"],
        },
    )
    assert r.status_code == 422 and "same client" in message(r)
    sh = node(client, "msp1", "sh1", ["search_head"])
    assert sh["customer_id"] is None
    r = client.post(
        "/environments/msp1/nodes",
        json={"host": "sh2", "roles": ["search_head"], "customer_id": "acme"},
    )
    assert r.status_code == 422
    r = client.delete("/environments/msp1/customers/acme")
    assert r.status_code == 409 and "nodes" in message(r)
    r = client.delete(f"/environments/msp1/nodes/{ds['id']}")
    assert r.status_code == 409  # hf1 receives packages through it


# --- nodes and credentials -------------------------------------------------------------------


def test_node_rules(client, pg, calls):
    dedicated(client)
    idx = node(client, "acme-prod", "idx1", ["indexer"], management_url=None)
    assert idx["receives"] == "never"
    r = client.post("/environments/acme-prod/nodes", json={"host": "idx1", "roles": ["indexer"]})
    assert r.status_code == 409  # one host per environment
    for body in (
        {"host": "x", "roles": []},
        {"host": "x", "roles": ["root"]},
        {"host": "x", "roles": ["search_head"], "serves": ["heavy_forwarders"]},
        {"host": "x y", "roles": ["search_head"]},
        {"host": "x", "roles": ["search_head"], "ca_pem": "not a certificate"},
    ):
        assert client.post("/environments/acme-prod/nodes", json=body).status_code == 422, body


def test_management_urls_go_through_check_url(client, pg, monkeypatch):
    """SSRF: loopback, link-local and plain http are refused before anything is stored or
    contacted (the real check_url; IP literals need no DNS)."""
    monkeypatch.setattr(env_api.net, "check_url", real_check_url)
    dedicated(client)
    for url in (
        "https://127.0.0.1:8089",
        "https://169.254.169.254:8089",
        "http://192.0.2.10:8089",
        "https://user:pw@192.0.2.10:8089",
    ):
        r = client.post(
            "/environments/acme-prod/nodes",
            json={"host": "h1", "management_url": url, "roles": ["search_head"]},
        )
        assert r.status_code == 422 and "management URL refused" in message(r), url
        r = client.post("/environments/acme-prod/discover", json={"url": url, "token": TOKEN_A})
        assert r.status_code == 422, url
    assert pg.conn.execute("SELECT count(*) AS n FROM nodes").fetchone()["n"] == 0
    assert all(e["outcome"] == "failure" for e in events(pg, "environment_node_create"))


def test_credentials_are_write_only(client, viewer, pg, calls, caplog):
    caplog.set_level(logging.DEBUG)
    dedicated(client)
    n = node(client, "acme-prod")
    r = set_token(client, "acme-prod", n["id"], TOKEN_A)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["set"] and out["kind"] == "search_token" and 4 <= out["days_left"] <= 5
    listed = viewer.get("/environments/acme-prod/credentials").json()["credentials"]
    assert [(c["kind"], c["set"]) for c in listed] == [
        ("search_token", True),
        ("deploy_token", False),
    ]
    assert "expires in" in client.get("/environments/acme-prod").json()["problems"][0]
    assert (
        viewer.put(
            f"/environments/acme-prod/nodes/{n['id']}/credentials/search_token",
            json={"value": TOKEN_B},
        ).status_code
        == 403
    )
    bad = set_token(client, "acme-prod", n["id"], "line1\nline2")
    assert bad.status_code == 422 and "line1" not in bad.text
    assert (
        client.delete(
            f"/environments/acme-prod/nodes/{n['id']}/credentials/deploy_token"
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/environments/acme-prod/nodes/{n['id']}/credentials/search_token"
        ).status_code
        == 204
    )
    assert pg.conn.execute("SELECT count(*) AS n FROM credentials").fetchone()["n"] == 0
    # never in a response, the audit, the ledger or the log
    audit = json.dumps(
        [dict(r) for r in pg.conn.execute("SELECT detail FROM auth_events")], default=str
    )
    ledger = json.dumps([dict(r) for r in pg.conn.execute("SELECT data FROM ledger")], default=str)
    for text in (r.text, json.dumps(listed), audit, ledger, caplog.text):
        assert TOKEN_A not in text and "synthetic-signature" not in text
    assert [e["outcome"] for e in events(pg, "credential_delete")] == ["failure", "success"]


def test_a_node_with_tokens_keeps_its_url(client, pg, calls):
    """A stored token never goes to a new endpoint: change the URL only after removing it."""
    dedicated(client)
    n = node(client, "acme-prod")
    set_token(client, "acme-prod", n["id"], TOKEN_A)
    body = {
        "host": n["host"],
        "management_url": "https://attacker.example.net:8089",
        "roles": ["search_head"],
        "expected_version": 1,
    }
    r = client.put(f"/environments/acme-prod/nodes/{n['id']}", json=body)
    assert r.status_code == 409 and "tokens" in message(r)
    client.delete(f"/environments/acme-prod/nodes/{n['id']}/credentials/search_token")
    r = client.put(f"/environments/acme-prod/nodes/{n['id']}", json=body)
    assert r.status_code == 200 and r.json()["version"] == 2
    assert client.put(f"/environments/acme-prod/nodes/{n['id']}", json=body).status_code == 409


def test_connection_test_uses_the_nodes_own_token(client, pg, calls):
    dedicated(client)
    n = node(client, "acme-prod", verify_tls=False)
    r = client.post(f"/environments/acme-prod/nodes/{n['id']}/test")
    assert r.status_code == 200 and not r.json()["ok"] and calls == []  # no token yet
    set_token(client, "acme-prod", n["id"], TOKEN_A)
    r = client.post(f"/environments/acme-prod/nodes/{n['id']}/test")
    assert r.status_code == 200 and r.json()["ok"], r.text
    assert calls == [
        {"url": n["management_url"], "token": TOKEN_A, "verify_tls": False, "ca": None}
    ]
    e = client.get("/environments/acme-prod").json()
    assert e["health"] == "warning" and e["splunk_version"] == "10.4.1"  # warning: token expiry
    cred = client.get("/environments/acme-prod/credentials").json()["credentials"]
    assert next(c for c in cred if c["set"])["last_verified_at"]
    r = client.post("/environments/acme-prod/test")
    assert r.status_code == 200 and r.json()["ok"] and len(r.json()["nodes"]) == 1
    assert client.post("/environments/lab/test").status_code == 409
    customer(client, "globex")
    env(client, "globex-air", model="dedicated", customer_id="globex", connected=False)
    r = client.post("/environments/globex-air/test")
    assert r.status_code == 409 and "handoff-only" in message(r)


def test_a_ca_bundle_is_stored_in_the_nodes_scope_and_used(client, pg, calls):
    pem = "-----BEGIN CERTIFICATE-----\nMIIBsynthetic\n-----END CERTIFICATE-----\n"
    dedicated(client)
    n = node(client, "acme-prod", ca_pem=pem)
    assert n["ca_set"] and "BEGIN" not in json.dumps(n)
    set_token(client, "acme-prod", n["id"], TOKEN_A)
    client.post(f"/environments/acme-prod/nodes/{n['id']}/test")
    assert calls[-1]["ca"] == pem


# --- isolation (adversarial) -----------------------------------------------------------------


def test_a_secret_of_environment_a_cannot_be_selected_read_or_tested_from_b(client, pg, calls):
    """T16: B's paths never reach A's node or token; a B credential row pointed at A's secret
    (a tampered or buggy row) is refused by the vault scope, and A's token is never sent."""
    dedicated(client, "env-a", "acme")
    dedicated(client, "env-b", "globex")
    a = node(client, "env-a", "sh-a.example.com")
    b = node(client, "env-b", "sh-b.example.com")
    assert set_token(client, "env-a", a["id"], TOKEN_A).status_code == 200
    # A's node through B's paths: missing, never A's data
    for method, path, body in (
        ("POST", f"/environments/env-b/nodes/{a['id']}/test", None),
        (
            "PUT",
            f"/environments/env-b/nodes/{a['id']}/credentials/search_token",
            {"value": TOKEN_B},
        ),
        ("DELETE", f"/environments/env-b/nodes/{a['id']}/credentials/search_token", None),
        (
            "PUT",
            f"/environments/env-b/nodes/{a['id']}",
            {"host": "x", "roles": ["search_head"], "expected_version": 1},
        ),
        ("DELETE", f"/environments/env-b/nodes/{a['id']}", None),
    ):
        r = client.request(method, path, json=body)
        assert r.status_code == 404 and "sh-a" not in r.text, (method, path)
    listed = client.get("/environments/env-b/credentials").json()["credentials"]
    assert {c["node_id"] for c in listed} == {b["id"]}
    # a DS of A cannot serve an HF of B
    ds = node(client, "env-a", "ds-a", ["deployment_server"], serves=["heavy_forwarders"])
    r = client.post(
        "/environments/env-b/nodes",
        json={"host": "hf-b", "roles": ["heavy_forwarder"], "ds_node_id": ds["id"]},
    )
    assert r.status_code == 422
    # tamper: B's credential row names A's secret id
    a_ref = pg.conn.execute("SELECT secret_id FROM credentials").fetchone()["secret_id"]
    pg.conn.execute(
        "INSERT INTO credentials (node_id, kind, secret_id) VALUES (%s, 'search_token', %s)",
        (b["id"], a_ref),
    )
    r = client.post(f"/environments/env-b/nodes/{b['id']}/test")
    assert r.status_code == 503 and TOKEN_A not in r.text
    assert calls == []  # A's token never left the vault
    # B's own token is used only for B
    pg.conn.execute("DELETE FROM credentials WHERE node_id = %s", (b["id"],))
    set_token(client, "env-b", b["id"], TOKEN_B)
    client.post("/environments/env-b/test")
    assert [c["token"] for c in calls] == [TOKEN_B]
    # A is untouched
    with Vault(pg.conn, KEK).use(a_ref, Scope("env-a")) as p:
        assert p.text() == TOKEN_A


def test_settings_scopes_come_from_the_tables(client, pg):
    shared(client)
    assert client.get("/settings/data_policy?environment=msp1").status_code == 200
    assert client.get("/settings/data_policy?environment=msp1&client=acme").status_code == 200
    assert client.get("/settings/data_policy?environment=msp1&client=initech").status_code == 404
    assert client.get("/settings/data_policy?environment=nowhere").status_code == 404
    assert client.get("/settings/data_policy?environment=lab&client=acme").status_code == 404
    r = client.put(
        "/settings/data_policy",
        json={
            "values": {"hosted_models_allowed": False},
            "expected_version": 0,
            "environment": "msp1",
            "client": "acme",
        },
    )
    assert r.status_code == 200, r.text
    r = client.put(
        "/settings/splunk",
        json={
            "values": {"host": "splunk.example.com"},
            "expected_version": 0,
            "environment": "msp1",
        },
    )
    assert r.status_code == 422 and "nodes" in message(r)


# --- discovery -------------------------------------------------------------------------------


def test_discovery_proposes_and_stores_only_what_is_confirmed(client, pg, calls, monkeypatch):
    seen = []

    def discover(url, token, verify_tls, ca_pem):
        seen.append((url, token, verify_tls))
        return [
            topology.ProposedNode(
                "sh1.example.com", "https://sh1.example.com:8089", ["search_head"], "this node"
            ),
            topology.ProposedNode(
                "idx1.example.com",
                "https://idx1.example.com:8089",
                ["indexer"],
                "distributed search peers",
            ),
        ]

    monkeypatch.setattr(env_api.topology, "discover", discover)
    dedicated(client)
    url = "https://sh1.example.com:8089"
    r = client.post("/environments/acme-prod/discover", json={"url": url, "token": TOKEN_A})
    assert r.status_code == 200, r.text
    assert [p["source"] for p in r.json()["proposals"]] == ["this node", "distributed search peers"]
    assert seen == [(url, TOKEN_A, True)] and TOKEN_A not in r.text
    assert pg.conn.execute("SELECT count(*) AS n FROM secrets").fetchone()["n"] == 0  # not stored
    assert pg.conn.execute("SELECT count(*) AS n FROM nodes").fetchone()["n"] == 0
    pick = r.json()["proposals"][0]
    body = {
        "entry_url": url,
        "nodes": [{k: pick[k] for k in ("host", "management_url", "roles")}],
        "token": TOKEN_A,
    }
    r = client.post("/environments/acme-prod/discover/confirm", json=body)
    assert r.status_code == 201, r.text
    assert [n["host"] for n in r.json()["nodes"]] == ["sh1.example.com"]
    cred = client.get("/environments/acme-prod/credentials").json()["credentials"]
    assert [c["kind"] for c in cred if c["set"]] == ["search_token"]
    assert client.post("/environments/acme-prod/discover/confirm", json=body).status_code == 409

    def refused(*_a):
        raise topology.DiscoveryError("the token was refused")

    monkeypatch.setattr(env_api.topology, "discover", refused)
    r = client.post("/environments/acme-prod/discover", json={"url": url, "token": TOKEN_B})
    assert r.status_code == 502 and "token was refused" in message(r)


# --- jobs and egress -------------------------------------------------------------------------


def upload(client, **form):
    return client.post("/uploads", files={"file": ("acme_fw.log", SAMPLE)}, data=form)


def test_upload_records_customer_and_sandbox(client, pg):
    dedicated(client)
    env(client, "sbx-2", kind="sandbox")
    assert upload(client, customer="nobody").status_code == 422
    r = upload(client, sandbox="acme-prod")
    assert r.status_code == 422 and "sandbox" in message(r)
    r = upload(client, sandbox="sbx-2")
    assert r.status_code == 409 and "only the sandbox lab" in message(r)
    r = upload(client, customer="acme")
    assert r.status_code == 201, r.text
    job = client.get(f"/runs/{r.json()['job']}").json()
    assert (job["customer_id"], job["sandbox_id"], job["kind"]) == ("acme", "lab", "build")
    assert client.delete("/customers/acme").status_code == 409  # used by environments and jobs


def test_hosted_allowed_reads_the_jobs_own_scopes(client, pg):
    """A customer's job is governed by its own scopes only; a job without a customer keeps
    Phase 16's rule: any stored scope that forbids hosted models refuses it (P17-H2)."""
    customer(client, "acme")
    customer(client, "globex")
    env(client, "acme-prod", model="dedicated", customer_id="acme")
    env(client, "msp1", model="msp_shared", index_pattern="cus_<client>_*")
    client.put("/environments/msp1/customers/globex", json={})
    svc = SettingsService(pg.conn, {})
    svc.set(DataPolicySettings, Scope("acme-prod"), {"hosted_models_allowed": False}, "t")
    assert not providers.hosted_allowed(pg.conn, {}, "lab", None)  # unattributed: fail closed
    assert providers.hosted_allowed(pg.conn, {}, "lab", "globex")
    assert not providers.hosted_allowed(pg.conn, {}, "lab", "acme")
    r = upload(client, customer="acme")
    assert r.status_code == 409 and "environment acme-prod" in message(r)
    svc.set(DataPolicySettings, Scope("msp1", "globex"), {"hosted_models_allowed": False}, "t")
    assert not providers.hosted_allowed(pg.conn, {}, "lab", "globex")
    assert "client globex in msp1" in providers.start_refusal(
        pg.conn, client.app.state.settings, {}, "lab", "globex"
    )
    r = upload(client)  # no customer: every stored scope counts
    assert r.status_code == 409 and "hosted" in message(r)
    svc.set(DataPolicySettings, Scope("acme-prod"), {"hosted_models_allowed": True}, "t")
    svc.set(DataPolicySettings, Scope("msp1", "globex"), {"hosted_models_allowed": True}, "t")
    assert providers.hosted_allowed(pg.conn, {}, "lab", None)
    svc.set(DataPolicySettings, PLATFORM, {"hosted_models_allowed": False}, "t")
    assert not providers.hosted_allowed(pg.conn, {}, "lab", None)
    assert not providers.hosted_allowed(pg.conn, {}, "lab", "globex")


def test_the_worker_refuses_a_job_on_another_sandbox(pg, pg_dsn, tmp_path):
    from conftest import FakeSplunk, fake_llm

    from parsemaxxing.orchestrator import worker as worker_mod

    s = dataclasses.replace(settings(tmp_path), dsn=pg_dsn, runs_dir=tmp_path / "r")
    pg.conn.execute(
        "INSERT INTO environments (id, name, kind, created_by, updated_by)"
        " VALUES ('sbx-2', 's', 'sandbox', 't', 't')"
    )
    sample = tmp_path / "s.log"
    sample.write_bytes(SAMPLE)
    pg.enqueue("oth00001", "o:1", "3" * 64, str(sample), {"auto_approve": True}, sandbox_id="sbx-2")
    w = worker_mod.Worker(
        s,
        "w1",
        out=lambda _: None,
        splunk=FakeSplunk([]),
        llm_factory=lambda: fake_llm(tmp_path, []),
    )
    assert w.once()
    row = pg.get("oth00001")
    assert row["status"] == "error" and "only the sandbox lab" in row["record"]["error"]


# --- appsec Phase 17 fixes -------------------------------------------------------------------


def test_confirm_stores_the_discovery_token_only_on_the_entry_node(client, pg, calls):
    """P17-H1: the token entered for one URL is never stored for the other nodes found."""
    dedicated(client)
    entry = "https://sh1.example.com:8089"
    body = {
        "entry_url": entry,
        "token": TOKEN_A,
        "nodes": [
            {"host": "sh1.example.com", "management_url": entry, "roles": ["search_head"]},
            {
                "host": "sh2.example.com",
                "management_url": "https://sh2.example.com:8089",
                "roles": ["search_head"],
                "verify_tls": False,
            },
        ],
    }
    r = client.post("/environments/acme-prod/discover/confirm", json=body)
    assert r.status_code == 201, r.text
    ids = {n["host"]: n["id"] for n in r.json()["nodes"]}
    rows = pg.conn.execute("SELECT name FROM secrets").fetchall()
    assert [x["name"] for x in rows] == [f"node.{ids['sh1.example.com']}.search_token"]
    creds = pg.conn.execute("SELECT node_id::text AS n FROM credentials").fetchall()
    assert [x["n"] for x in creds] == [ids["sh1.example.com"]]
    detail = events(pg, "environment_discover_confirm")[-1]["detail"]
    assert detail["token_on"] == ids["sh1.example.com"] and detail["verify_tls"] == [True, False]


def test_confirm_without_a_matching_entry_node_stores_no_token(client, pg, calls):
    dedicated(client)
    body = {
        "entry_url": "https://sh9.example.com:8089",
        "token": TOKEN_A,
        "nodes": [{"host": "sh1", "management_url": "https://sh1:8089", "roles": ["indexer"]}],
    }
    assert client.post("/environments/acme-prod/discover/confirm", json=body).status_code == 201
    assert pg.conn.execute("SELECT count(*) AS n FROM secrets").fetchone()["n"] == 0
    missing = {k: body[k] for k in ("nodes", "token")}
    r = client.post("/environments/acme-prod/discover/confirm", json=missing)
    assert r.status_code == 422


def test_environment_test_has_an_overall_deadline(client, pg, calls, monkeypatch):
    """P17-M1: once the budget is spent the remaining nodes are skipped, not tested."""
    dedicated(client)
    for host in ("sh1", "sh2", "sh3"):
        n = node(client, "acme-prod", host)
        set_token(client, "acme-prod", n["id"], TOKEN_A)
    monkeypatch.setattr(env_api, "ENV_TEST_BUDGET_S", -1)  # spent before the first node
    r = client.post("/environments/acme-prod/test")
    assert r.status_code == 200 and not r.json()["ok"]
    assert all("out of time" in x["steps"][0]["detail"] for x in r.json()["nodes"])
    assert calls == []
    assert events(pg, "environment_test")[-1]["detail"]["skipped"] == 3


def test_node_ca_audit_and_client_change_with_a_ca(client, pg, calls):
    """P17-L2 (CA in the audit) and P17-L6 (a CA keeps its node's client)."""
    pem = "-----BEGIN CERTIFICATE-----\nMIIBsynthetic\n-----END CERTIFICATE-----\n"
    customer(client, "acme")
    customer(client, "globex")
    env(client, "msp1", model="msp_shared", index_pattern="cus_<client>_*")
    for cid in ("acme", "globex"):
        client.put(f"/environments/msp1/customers/{cid}", json={})
    n = node(client, "msp1", "hf1", ["heavy_forwarder"], customer_id="acme", ca_pem=pem)
    assert events(pg, "environment_node_create")[-1]["detail"]["ca"] is True
    body = {
        "host": "hf1",
        "management_url": n["management_url"],
        "roles": ["heavy_forwarder"],
        "customer_id": "globex",
        "expected_version": 1,
    }
    r = client.put(f"/environments/msp1/nodes/{n['id']}", json=body)
    assert r.status_code == 409 and "CA bundle" in message(r)
    same = body | {"customer_id": "acme", "clear_ca": True}
    r = client.put(f"/environments/msp1/nodes/{n['id']}", json=same)
    assert r.status_code == 200 and not r.json()["ca_set"]
    assert events(pg, "environment_node_update")[-1]["detail"]["ca"] == "cleared"
    r = client.put(f"/environments/msp1/nodes/{n['id']}", json=body | {"expected_version": 2})
    assert r.status_code == 200 and r.json()["customer_id"] == "globex"
    r = client.put(
        f"/environments/msp1/nodes/{n['id']}", json=body | {"expected_version": 3, "ca_pem": pem}
    )
    assert r.status_code == 200 and r.json()["ca_set"]
    assert events(pg, "environment_node_update")[-1]["detail"]["ca"] == "set"


def test_discover_audit_records_verify_tls(client, pg, calls, monkeypatch):
    monkeypatch.setattr(env_api.topology, "discover", lambda *_a: [])
    dedicated(client)
    body = {"url": "https://sh1.example.com:8089", "token": TOKEN_A, "verify_tls": False}
    assert client.post("/environments/acme-prod/discover", json=body).status_code == 200
    assert events(pg, "environment_discover")[-1]["detail"]["verify_tls"] is False


def test_role_script_takes_indexes_for_a_dedicated_environment(client, viewer):
    """P17-L4."""
    dedicated(client)
    r = viewer.get("/environments/acme-prod/role-script?indexes=acme_fw,acme_vpn_*")
    assert r.status_code == 200 and "warning" not in r.json()
    assert "acme_fw" in r.json()["script"] and "acme_vpn_*" in r.json()["script"]


def test_role_script_defaults_to_the_shared_allowlists(client):
    shared(client)
    r = client.get("/environments/msp1/role-script")
    script = r.json()["script"]
    assert "cus_acme_*" in script and "cus_globex_*" in script and "globex_fw" in script
    assert "warning" not in r.json()


def test_role_script_refuses_a_bad_index(client):
    dedicated(client)
    r = client.get("/environments/acme-prod/role-script", params={"indexes": "ok,bad;rm -rf"})
    assert r.status_code == 422 and "rm -rf" not in r.text


def test_role_script_without_indexes_warns(client):
    dedicated(client)
    r = client.get("/environments/acme-prod/role-script")
    assert r.status_code == 200
    assert r.json()["warning"] == "the read role can search only _internal"
    assert client.get("/environments/acme-prod/role-script?indexes=,").json()["warning"]
