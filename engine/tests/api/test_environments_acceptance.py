"""Phase 17 acceptance criteria and threat model T16, through the API on real PostgreSQL.

Splunk is never contacted: the real check_node and discover run over the fake Transport
(tests/environments/fakes.py), and check_url resolves every host to one private address
through an injected resolver instead of DNS.
"""

import functools
import socket

import pytest
import test_environments_api as base
from test_environments_api import (
    KEK,
    TOKEN_A,
    TOKEN_B,
    customer,
    dedicated,
    env,
    events,
    message,
    node,
    set_token,
    shared,
    upload,
)

from parsemaxxing.environments import connectivity, net, topology
from parsemaxxing.environments.service_accounts import READ_CAPABILITIES
from parsemaxxing.orchestrator import providers
from parsemaxxing.secrets import Vault
from parsemaxxing.settings import DataPolicySettings, Scope, SettingsService
from tests.environments.fakes import FakeTransport, entry, jwt

# the base module's fixtures, shared by name
app, calls, client = base.app, base.calls, base.client

ADDR = "10.1.2.3"
REAL_CHECK_URL = net.check_url


def fake_dns(monkeypatch):
    """The real check_url, resolving every host to one private address (no DNS)."""
    monkeypatch.setattr(
        "parsemaxxing.api.environments_api.net.check_url",
        lambda url, resolver=None: REAL_CHECK_URL(url, lambda host, port: [ADDR]),
    )


def splunk(version: str, roles=("search_head",)) -> dict:
    return {
        "authentication/current-context": (
            200,
            [entry({"username": "parsemaxxing_read", "capabilities": list(READ_CAPABILITIES)})],
        ),
        "server/info": (200, [entry({"version": version, "server_roles": list(roles)})]),
        "server/roles": (200, [entry({"role_list": list(roles)})]),
    }


def real_check_over(monkeypatch, transport: FakeTransport) -> None:
    monkeypatch.setattr(
        "parsemaxxing.api.environments_api.connectivity.check_node",
        functools.partial(connectivity.check_node, transport=transport),
    )


# --- D10: a node below 10.2 fails with the supported-versions message ------------------------


@pytest.mark.parametrize("version", ["9.4.2", "10.1.9", "8.2.12"])
def test_a_node_below_10_2_fails_the_test_route_with_the_d10_message(
    client, pg, monkeypatch, version
):
    fake_dns(monkeypatch)
    t = FakeTransport(splunk(version))
    real_check_over(monkeypatch, t)
    dedicated(client)
    n = node(client, "acme-prod")
    set_token(client, "acme-prod", n["id"], jwt(2_000_000_000))
    r = client.post(f"/environments/acme-prod/nodes/{n['id']}/test")
    assert r.status_code == 200, r.text
    out = r.json()
    said = f"Splunk Enterprise {version} is not supported; Parsemaxxing supports 10.2 and later"
    step = next(s for s in out["steps"] if s["name"] == "version")
    assert not out["ok"] and not step["ok"] and step["detail"] == said
    assert step["fix"] == "Upgrade the node to Splunk Enterprise 10.2 or later"
    assert any(c[0] == "get" and c[3].startswith("/services/server/info") for c in t.calls)
    e = client.get("/environments/acme-prod").json()
    assert e["health"] == "failing" and said in e["problems"]
    assert e["nodes"][0]["last_check"]["ok"] is False
    cred = client.get("/environments/acme-prod/credentials").json()["credentials"]
    assert all(c["last_verified_at"] is None for c in cred)  # a failed test verifies nothing
    assert [x["detail"]["ok"] for x in events(pg, "environment_node_test")] == [False]


def test_10_2_is_the_first_supported_version(client, pg, monkeypatch):
    fake_dns(monkeypatch)
    real_check_over(monkeypatch, FakeTransport(splunk("10.2.0")))
    dedicated(client)
    n = node(client, "acme-prod")
    set_token(client, "acme-prod", n["id"], jwt(2_000_000_000))
    out = client.post(f"/environments/acme-prod/nodes/{n['id']}/test").json()
    assert out["ok"], out
    assert client.get("/environments/acme-prod").json()["splunk_version"] == "10.2.0"


def test_a_handoff_only_version_below_10_2_is_named(client):
    dedicated(client, connected=False)
    r = client.post(
        "/environments/acme-prod/nodes",
        json={"host": "sh1", "roles": ["search_head"], "splunk_version": "9.4.2"},
    )
    assert r.status_code == 201  # recorded as entered; the environment says why it is unusable
    client.put("/environments/acme-prod", json={"splunk_version": "9.4.2", "expected_version": 1})
    problems = client.get("/environments/acme-prod").json()["problems"]
    assert (
        "Splunk Enterprise 9.4.2 is not supported; Parsemaxxing supports 10.2 and later" in problems
    )


# --- multi-role nodes ------------------------------------------------------------------------


def test_discovery_keeps_every_role_of_a_multi_role_node():
    """An HF that is also a deployment server, and one host reported by two sources (cluster
    manager and SHC deployer), each come back as one proposal with every role."""
    t = FakeTransport(
        {
            **splunk("10.4.1", ("heavyweight_forwarder", "deployment_server")),
            "shcluster/config": (
                200,
                [entry({"conf_deploy_fetch_url": "https://mgmt.example.com:8089"})],
            ),
            "cluster/config": (200, [entry({"manager_uri": "https://mgmt.example.com:8089"})]),
            "search/distributed/peers": (
                200,
                [entry({"server_roles": ["indexer", "search_head"]}, name="aio.example.com:8089")],
            ),
        }
    )
    found = {
        p.host: p for p in topology.discover("https://hfds.example.com:8089", "tok", transport=t)
    }
    assert found["hfds.example.com"].roles == ["deployment_server", "heavy_forwarder"]
    assert found["mgmt.example.com"].roles == ["cluster_manager", "shc_deployer"]
    assert found["mgmt.example.com"].source == "SHC deployer setting, indexer cluster setting"
    assert found["aio.example.com"].roles == ["standalone"]


def test_a_multi_role_node_is_confirmed_and_stored_with_every_role(client, pg, monkeypatch):
    fake_dns(monkeypatch)
    t = FakeTransport(splunk("10.4.1", ("heavyweight_forwarder", "deployment_server")))
    monkeypatch.setattr(
        "parsemaxxing.api.environments_api.topology.discover",
        functools.partial(topology.discover, transport=t),
    )
    dedicated(client)
    url = "https://hfds.example.com:8089"
    r = client.post("/environments/acme-prod/discover", json={"url": url, "token": TOKEN_A})
    assert r.status_code == 200, r.text
    (p,) = r.json()["proposals"]
    assert p["roles"] == ["deployment_server", "heavy_forwarder"]
    pick = {k: p[k] for k in ("host", "management_url", "roles")} | {
        "serves": ["universal_forwarders"]
    }
    r = client.post(
        "/environments/acme-prod/discover/confirm",
        json={"entry_url": url, "nodes": [pick], "token": TOKEN_A},
    )
    assert r.status_code == 201, r.text
    stored = client.get("/environments/acme-prod").json()["nodes"]
    assert [(n["roles"], n["serves"], n["receives"]) for n in stored] == [
        (["deployment_server", "heavy_forwarder"], ["universal_forwarders"], "direct")
    ]
    # the connection test reads both roles back from the node
    real_check_over(monkeypatch, t)
    out = client.post(f"/environments/acme-prod/nodes/{stored[0]['id']}/test").json()
    roles = next(s for s in out["steps"] if s["name"] == "roles")
    assert roles["ok"] and roles["detail"] == "deployment_server, heavyweight_forwarder"


# --- T16.5: overlapping allowlists through the API -------------------------------------------


def test_a_client_whose_allowlist_overlaps_another_is_refused(client, pg):
    customer(client, "acme")
    customer(client, "acme-eu")
    env(client, "msp2", model="msp_shared", index_pattern="cus_<client>*")
    assert client.put("/environments/msp2/customers/acme", json={}).status_code == 200
    r = client.put("/environments/msp2/customers/acme-eu", json={})
    assert r.status_code == 422 and "acme and acme-eu" in message(r)  # cus_acme* covers cus_acme-eu
    assert client.get("/environments/msp2").json()["customers"] == ["acme"]
    assert [e["outcome"] for e in events(pg, "environment_client_set")] == ["success", "failure"]


def test_broadening_the_index_pattern_into_an_overlap_is_refused(client):
    shared(client)  # msp1: acme and globex on cus_<client>_*
    r = client.put("/environments/msp1", json={"index_pattern": "<client>*", "expected_version": 1})
    assert r.status_code == 200  # acme* and globex* never meet
    customer(client, "acme-eu")
    r = client.put("/environments/msp1/customers/acme-eu", json={})
    assert r.status_code == 422  # acme* would match acme-eu's indexes
    r = client.put(
        "/environments/msp1", json={"index_pattern": "cus*<client>*", "expected_version": 2}
    )
    assert r.status_code == 422 and "two clients" in message(r)
    assert client.get("/environments/msp1").json()["index_pattern"] == "<client>*"


def test_a_wildcard_exception_that_reaches_another_client_is_refused(client):
    shared(client)
    for exc in (["cus_*"], ["cus_g*"], ["c*_globex_web"]):
        r = client.put("/environments/msp1/customers/acme", json={"exceptions": exc})
        assert r.status_code == 422, exc
    for exc in (["*"], ["_internal"], ["_audit"], ["*_globex_*"]):
        r = client.put("/environments/msp1/customers/acme", json={"exceptions": exc})
        assert r.status_code == 422, exc
    assert client.get("/environments/msp1/indexes?customer=acme").json()["allowlist"] == [
        "cus_acme_*"
    ]


def test_an_allowlist_is_only_read_inside_its_own_environment(client):
    """Customer id swapped in the path: a client of another shared environment, a dedicated
    customer, and malformed ids are never answered with an allowlist."""
    shared(client)
    customer(client, "initech")
    env(client, "msp2", model="msp_shared", index_pattern="tenant_<client>")
    client.put("/environments/msp2/customers/initech", json={})
    dedicated(client, "acme-prod", "acme")
    assert client.get("/environments/msp1/indexes?customer=initech").status_code == 404
    assert client.get("/environments/msp2/indexes?customer=acme").status_code == 404
    assert client.get("/environments/acme-prod/indexes?customer=acme").status_code == 404
    for bad in ("acme*", "../globex", "ACME", "-acme", "acme%0a"):
        r = client.get(f"/environments/msp1/indexes?customer={bad}")
        assert r.status_code in (404, 422) and "cus_" not in r.text, bad


# --- T16.7: one environment's secret never selected, read or tested from another ------------


def secret_rows(pg) -> list[tuple]:
    return [
        (r["environment"], r["client"], r["name"], r["version"])
        for r in pg.conn.execute(
            "SELECT environment, client, name, version FROM secrets ORDER BY 1, 2, 3"
        )
    ]


def test_bs_node_under_as_path_writes_nothing(client, pg, calls):
    """The mirror of the existing B-path test: B's node id under A's path is a 404 and no vault
    row changes in either scope."""
    dedicated(client, "env-a", "acme")
    dedicated(client, "env-b", "globex")
    node(client, "env-a", "sh-a.example.com")
    b = node(client, "env-b", "sh-b.example.com")
    set_token(client, "env-b", b["id"], TOKEN_B)
    before = secret_rows(pg)
    for kind in ("search_token", "deploy_token"):
        r = set_token(client, "env-a", b["id"], TOKEN_A, kind)
        assert r.status_code == 404 and "sh-b" not in r.text
    r = client.post(f"/environments/env-a/nodes/{b['id']}/test")
    assert r.status_code == 404 and calls == []
    assert secret_rows(pg) == before
    with Vault(pg.conn, KEK).use(
        pg.conn.execute("SELECT secret_id FROM credentials").fetchone()["secret_id"],
        Scope("env-b"),
    ) as p:
        assert p.text() == TOKEN_B
    assert all(e["outcome"] == "failure" for e in events(pg, "credential_set")[1:])


def test_a_tampered_ca_reference_to_another_environment_is_refused(client, pg, calls):
    pem = "-----BEGIN CERTIFICATE-----\nMIIBsynthetic\n-----END CERTIFICATE-----\n"
    dedicated(client, "env-a", "acme")
    dedicated(client, "env-b", "globex")
    a = node(client, "env-a", "sh-a.example.com", ca_pem=pem)
    b = node(client, "env-b", "sh-b.example.com")
    set_token(client, "env-b", b["id"], TOKEN_B)
    a_ca = pg.conn.execute("SELECT ca_secret_id FROM nodes WHERE id = %s", (a["id"],)).fetchone()[
        "ca_secret_id"
    ]
    pg.conn.execute("UPDATE nodes SET ca_secret_id = %s WHERE id = %s", (a_ca, b["id"]))
    r = client.post(f"/environments/env-b/nodes/{b['id']}/test")
    assert r.status_code == 503 and "BEGIN" not in r.text
    assert calls == []  # B's token never went out with A's CA


def test_client_scopes_in_a_shared_environment_do_not_mix(client, pg, calls):
    """Two clients' HFs in one environment: each token lives in its client scope, and a node
    with a token cannot be moved to the other client (the token would change scope)."""
    shared(client)
    ha = node(client, "msp1", "hf-acme", ["heavy_forwarder"], customer_id="acme")
    hg = node(client, "msp1", "hf-globex", ["heavy_forwarder"], customer_id="globex")
    set_token(client, "msp1", ha["id"], TOKEN_A)
    set_token(client, "msp1", hg["id"], TOKEN_B)
    rows = {(r[0], r[1]) for r in secret_rows(pg)}
    assert rows == {("msp1", "acme"), ("msp1", "globex")}
    move = {"host": "hf-acme", "roles": ["heavy_forwarder"], "customer_id": "globex"}
    r = client.put(f"/environments/msp1/nodes/{ha['id']}", json=move | {"expected_version": 1})
    assert r.status_code == 409 and "customer_id" in message(r)
    # tamper: acme's HF row points at globex's secret
    g_ref = pg.conn.execute(
        "SELECT secret_id FROM credentials WHERE node_id = %s", (hg["id"],)
    ).fetchone()["secret_id"]
    pg.conn.execute("UPDATE credentials SET secret_id = %s WHERE node_id = %s", (g_ref, ha["id"]))
    r = client.post(f"/environments/msp1/nodes/{ha['id']}/test")
    assert r.status_code == 503 and TOKEN_B not in r.text and calls == []


def test_clone_never_copies_nodes_credentials_or_secrets(client, pg, calls):
    dedicated(client, "env-a", "acme")
    a = node(client, "env-a", "sh-a.example.com")
    set_token(client, "env-a", a["id"], TOKEN_A)
    set_token(client, "env-a", a["id"], TOKEN_B, "deploy_token")
    SettingsService(pg.conn, {}).set(
        DataPolicySettings, Scope("env-a"), {"hosted_models_allowed": False}, "t"
    )
    r = client.post(
        "/environments",
        json={
            "id": "env-c",
            "name": "c",
            "kind": "production",
            "sandbox_id": "lab",
            "model": "dedicated",
            "customer_id": "acme",
            "clone_from": "env-a",
        },
    )
    assert r.status_code == 201, r.text
    assert TOKEN_A not in r.text and TOKEN_B not in r.text and r.json()["nodes"] == []
    assert [x for x in secret_rows(pg) if x[0] == "env-c"] == []
    assert client.get("/environments/env-c/credentials").json()["credentials"] == []
    stored = SettingsService(pg.conn, {}).stored(DataPolicySettings, Scope("env-c"))[0]
    assert stored == {"hosted_models_allowed": False}  # the non-secret policy is copied


# --- handoff-only: no network path at all ----------------------------------------------------


def test_a_handoff_only_environment_never_touches_the_network(client, pg, monkeypatch):
    touched: list[str] = []

    def boom(name):
        def f(*_a, **_k):
            touched.append(name)
            raise AssertionError(f"network: {name}")

        return f

    for name in ("resolve", "tcp", "tls", "get"):
        monkeypatch.setattr(connectivity.Transport, name, boom(f"Transport.{name}"))
    monkeypatch.setattr(net, "resolve", boom("net.resolve"))
    monkeypatch.setattr(net, "check_url", boom("net.check_url"))
    monkeypatch.setattr(connectivity, "check_node", boom("check_node"))
    monkeypatch.setattr(topology, "discover", boom("discover"))
    monkeypatch.setattr(socket, "create_connection", boom("socket.create_connection"))

    customer(client, "acme")
    r = client.post(
        "/environments",
        json={
            "id": "acme-air",
            "name": "Acme air-gapped",
            "kind": "production",
            "sandbox_id": "lab",
            "model": "dedicated",
            "customer_id": "acme",
            "connected": False,
            "splunk_version": "10.4.2",
        },
    )
    assert r.status_code == 201, r.text
    sh = node(
        client,
        "acme-air",
        "sh1.example.com",
        ["search_head", "shc_member"],
        splunk_version="10.4.2",
    )
    node(client, "acme-air", "hf1.example.com", ["heavy_forwarder"], management_url=None)
    # an unchecked URL is stored but never used while the environment is handoff-only
    node(client, "acme-air", "hf2", ["heavy_forwarder"], management_url="https://127.0.0.1:8089")
    upd = {"host": "sh1.example.com", "roles": ["search_head"], "expected_version": 1}
    assert client.put(f"/environments/acme-air/nodes/{sh['id']}", json=upd).status_code == 200
    for path, body in (
        (f"/environments/acme-air/nodes/{sh['id']}/test", None),
        ("/environments/acme-air/test", None),
        ("/environments/acme-air/discover", {"url": "https://sh1.example.com:8089", "token": "t"}),
        (
            "/environments/acme-air/discover/confirm",
            {
                "entry_url": "https://x.example.com:8089",
                "nodes": [{"host": "x", "roles": ["search_head"]}],
                "token": "t",
            },
        ),
    ):
        r = client.post(path, json=body)
        assert r.status_code == 409 and "handoff-only" in message(r), path
    e = client.get("/environments/acme-air").json()
    assert e["health"] == "offline" and len(e["nodes"]) == 3
    assert touched == []


def test_a_handoff_url_is_checked_when_the_environment_connects(client, pg, monkeypatch, calls):
    """Switching to connected never sends a token to a URL stored unchecked while offline."""
    fake_dns(monkeypatch)
    dedicated(client, connected=False)
    n = node(
        client, "acme-prod", "hf2", ["heavy_forwarder"], management_url="https://127.0.0.1:8089"
    )
    set_token(client, "acme-prod", n["id"], TOKEN_A)
    r = client.put("/environments/acme-prod", json={"connected": True, "expected_version": 1})
    assert r.status_code == 200
    out = client.post(f"/environments/acme-prod/nodes/{n['id']}/test").json()
    assert not out["ok"] and out["steps"][0]["name"] == "url" and calls == []


# --- egress: the job's own customer scopes ---------------------------------------------------


def forbid(pg, scope: Scope):
    SettingsService(pg.conn, {}).set(
        DataPolicySettings, scope, {"hosted_models_allowed": False}, "t"
    )


def test_a_shared_environment_policy_binds_its_clients_only(client, pg):
    shared(client)  # msp1: acme, globex
    customer(client, "initech")
    forbid(pg, Scope("msp1"))
    assert not providers.hosted_allowed(pg.conn, {}, "lab", "acme")
    assert not providers.hosted_allowed(pg.conn, {}, "lab", "globex")
    assert providers.hosted_allowed(pg.conn, {}, "lab", "initech")  # not a client of msp1
    # a job with no customer is not attributed: every stored policy binds it (appsec P17-H2)
    assert not providers.hosted_allowed(pg.conn, {}, "lab", None)
    reason = providers.start_refusal(pg.conn, client.app.state.settings, {}, "lab", "acme")
    assert reason and "environment msp1" in reason


def test_one_forbidding_environment_of_a_customer_is_enough(client, pg):
    """A customer in a dedicated and a shared environment: either one forbidding blocks."""
    shared(client)
    env(client, "acme-prod", model="dedicated", customer_id="acme")
    from parsemaxxing.environments import store as es

    got = es.job_scopes(pg.conn, "lab", "acme")
    assert got == [
        Scope(),
        Scope("lab"),
        Scope("acme-prod"),
        Scope("msp1"),
        Scope("msp1", "acme"),
    ]
    assert Scope("msp1", "globex") not in got
    forbid(pg, Scope("msp1", "globex"))  # another client's policy never binds acme
    assert providers.hosted_allowed(pg.conn, {}, "lab", "acme")
    forbid(pg, Scope("acme-prod"))
    assert not providers.hosted_allowed(pg.conn, {}, "lab", "acme")


def test_the_worker_builds_the_jobs_client_from_its_customer(client, pg, pg_dsn, tmp_path):
    """At claim and at the LLM choke point the worker uses the job's own customer scopes."""
    import dataclasses

    from conftest import settings

    from parsemaxxing.orchestrator import worker as worker_mod

    customer(client, "acme")
    customer(client, "globex")
    env(client, "acme-prod", model="dedicated", customer_id="acme")
    forbid(pg, Scope("acme-prod"))
    s = dataclasses.replace(settings(tmp_path), dsn=pg_dsn, runs_dir=tmp_path / "r")
    w = worker_mod.Worker(s, "w1", out=lambda _: None)
    assert w.llm_for({"sandbox_id": "lab", "customer_id": "acme"}).hosted_allowed is False
    assert w.llm_for({"sandbox_id": "lab", "customer_id": "globex"}).hosted_allowed is True
    assert w.llm_for({"sandbox_id": "lab", "customer_id": None}).hosted_allowed is False
    reason = w.refusal({"sandbox_id": "lab", "customer_id": "acme"})
    assert reason and "environment acme-prod" in reason
    assert w.refusal({"sandbox_id": "lab", "customer_id": "globex"}) is None


def test_a_policy_set_after_upload_ends_the_customers_job_at_claim(client, pg, pg_dsn, tmp_path):
    import dataclasses

    from conftest import FakeSplunk, fake_llm, settings

    from parsemaxxing.orchestrator import worker as worker_mod

    dedicated(client)
    r = upload(client, customer="acme")
    assert r.status_code == 201, r.text
    job = r.json()["job"]
    forbid(pg, Scope("acme-prod"))  # after the API check: the worker refuses on its own
    s = dataclasses.replace(settings(tmp_path), dsn=pg_dsn, runs_dir=tmp_path / "r")
    llm = fake_llm(tmp_path, [])
    w = worker_mod.Worker(
        s, "w1", out=lambda _: None, splunk=FakeSplunk([]), llm_factory=lambda: llm
    )
    assert w.once()
    row = pg.get(job)
    assert row["status"] == "error" and "environment acme-prod" in row["record"]["error"]
    assert not llm._client.requests


# --- lab: the virtual node is read-only ------------------------------------------------------


def test_labs_node_writes_are_refused(client, pg, calls):
    fake = "00000000-0000-4000-8000-000000000001"
    body = {"host": "splunk.example.com", "roles": ["standalone"]}
    for method, path, json_body in (
        ("POST", "/environments/lab/nodes", body),
        ("PUT", "/environments/lab/nodes/settings", body | {"expected_version": 1}),
        ("DELETE", "/environments/lab/nodes/settings", None),
        ("PUT", "/environments/lab/nodes/settings/credentials/search_token", {"value": "x"}),
        ("PUT", f"/environments/lab/nodes/{fake}", body | {"expected_version": 1}),
        ("DELETE", f"/environments/lab/nodes/{fake}", None),
        ("PUT", f"/environments/lab/nodes/{fake}/credentials/search_token", {"value": "x"}),
        ("POST", f"/environments/lab/nodes/{fake}/test", None),
        ("POST", "/environments/lab/discover", {"url": "https://sh1.example.com", "token": "t"}),
        (
            "POST",
            "/environments/lab/discover/confirm",
            {
                "entry_url": "https://sh9.example.com:8089",
                "nodes": [{"host": "sh9", "roles": ["standalone"]}],
                "token": "t",
            },
        ),
        ("POST", "/environments/lab/test", None),
    ):
        r = client.request(method, path, json=json_body)
        assert r.status_code in (404, 409, 422), (method, path, r.status_code)
    assert pg.conn.execute("SELECT count(*) AS n FROM nodes").fetchone()["n"] == 0
    assert pg.conn.execute("SELECT count(*) AS n FROM credentials").fetchone()["n"] == 0
    assert calls == []
    # the kind and the missing sandbox of lab cannot change either
    r = client.put("/environments/lab", json={"kind": "production", "expected_version": 1})
    assert r.status_code == 422
    r = client.put("/environments/lab", json={"sandbox_id": "lab", "expected_version": 1})
    assert r.status_code == 422


def test_a_node_row_planted_on_lab_cannot_be_edited(client, pg, calls):
    """Defence in depth: even a row in nodes for lab (not creatable through the API) is never
    edited or given a token through it."""
    nid = pg.conn.execute(
        "INSERT INTO nodes (environment_id, host, management_url, roles)"
        " VALUES ('lab', 'planted.example.com', 'https://planted.example.com:8089',"
        " ARRAY['standalone']) RETURNING id"
    ).fetchone()["id"]
    body = {"host": "planted.example.com", "roles": ["standalone"], "expected_version": 1}
    r = client.put(f"/environments/lab/nodes/{nid}", json=body)
    assert r.status_code == 409
    r = client.post(f"/environments/lab/nodes/{nid}/test")
    assert r.status_code == 409 and calls == []
    r = client.put(f"/environments/lab/nodes/{nid}/credentials/search_token", json={"value": "x"})
    assert r.status_code == 409, r.text
    assert pg.conn.execute("SELECT count(*) AS n FROM credentials").fetchone()["n"] == 0
