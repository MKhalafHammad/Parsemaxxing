"""Phase 16 LLM API against real PostgreSQL: provider CRUD with versions, write-only keys,
probe-before-assign, delete-in-use, egress at run creation, usage. The probe is faked."""

import dataclasses
import logging
import os

import pytest
from conftest import FIXTURES, api_client, settings, sign_in

from parsemaxxing.api import app as api
from parsemaxxing.api import llm_api
from parsemaxxing.auth import events
from parsemaxxing.llm import ModeTry, ProbeResult, Usage
from parsemaxxing.secrets import Kek
from parsemaxxing.settings import (
    PLATFORM,
    DataPolicySettings,
    LlmSettings,
    RunSettings,
    Scope,
    SettingsService,
)

KEY = "sk-test-PROVIDERKEY-7f3a"  # gitleaks:allow - synthetic
KEY2 = "sk-test-PROVIDERKEY-9c1d"  # gitleaks:allow - synthetic
SAMPLE = (FIXTURES / "acme_fw.log").read_bytes()


def passing(*_a, **_k) -> ProbeResult:
    return ProbeResult(
        ok=True,
        mode="json_schema",
        tries=[ModeTry(mode="json_schema", ok=True)],
        latency_ms=5,
        usage=Usage(input_tokens=10, output_tokens=5, cost_usd=0.0001),
    )


@pytest.fixture
def app(pg, pg_dsn, tmp_path):
    s = dataclasses.replace(settings(tmp_path), runs_dir=tmp_path / "runs")
    return api.create_app(s, dsn=pg_dsn, migrate=True, kek=Kek(os.urandom(32)))


@pytest.fixture
def client(app, pg):
    with api_client(app) as c:
        sign_in(c, pg.conn, "admin1")
        yield c


def body(pid="acme-cloud", hosting="hosted", **kw) -> dict:
    out = {
        "name": pid,
        "kind": "openai_compatible",
        "base_url": "https://llm.example.com/v1",
        "model": "model-a",
        "hosting": hosting,
        "price_in_per_mtok": 1.0,
        "price_out_per_mtok": 2.0,
    }
    return {"id": pid, **out, **kw}


def create(client, pid="acme-cloud", **kw):
    r = client.post("/llm/providers", json=body(pid, **kw))
    assert r.status_code == 201, r.text
    return r.json()


def probe_ok(client, monkeypatch, pid):
    monkeypatch.setattr(llm_api, "probe", passing)
    r = client.post(f"/llm/providers/{pid}/test")
    assert r.status_code == 200 and r.json()["ok"], r.text


def no_hosted(pg):
    SettingsService(pg.conn, {}).set(
        DataPolicySettings, PLATFORM, {"hosted_models_allowed": False}, "t"
    )


def upload(client):
    return client.post("/uploads", files={"file": ("acme_fw.log", SAMPLE)})


# --- providers -------------------------------------------------------------------------------


def test_empty_registry_shows_the_read_only_v1_provider(client):
    providers = client.get("/llm/providers").json()["providers"]
    assert [p["id"] for p in providers] == ["default"]
    assert providers[0]["source"] == "v1" and providers[0]["hosting"] == "hosted"
    agents = client.get("/llm/agents").json()["agents"]
    assert {a["agent"]: a["primary"] for a in agents}["profiler"] == "default"
    assert {a["agent"]: a["built"] for a in agents} == {
        "profiler": True,
        "index_time": True,
        "extraction": True,
        "cim_mapper": True,
        "router": False,
        "drift_analyst": False,
    }
    presets = client.get("/llm/presets").json()["presets"]
    assert {"name", "kind", "base_url", "hosting"} == set(presets[0])


def test_create_update_conflict_and_the_key_is_never_returned(client, pg, caplog):
    caplog.set_level(logging.DEBUG)
    p = create(client, api_key=KEY)
    assert p["api_key_set"] and p["api_key_updated_at"] and p["version"] == 1
    assert p["source"] == "registry" and p["probe"] is None
    assert client.post("/llm/providers", json=body()).status_code == 409  # id exists
    assert client.post("/llm/providers", json=body("default")).status_code == 422

    upd = body(name="renamed", expected_version=1)
    upd.pop("id")
    r = client.put("/llm/providers/acme-cloud", json=upd)
    assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["name"] == "renamed"
    assert client.put("/llm/providers/acme-cloud", json=upd).status_code == 409  # stale version
    assert client.put("/llm/providers/nope", json=upd).status_code == 404

    # a new base URL needs the key again (no stored key to a new endpoint)
    moved = {**upd, "base_url": "https://other.example.com/v1", "expected_version": 2}
    r = client.put("/llm/providers/acme-cloud", json=moved)
    assert r.status_code == 422 and "API key again" in r.json()["error"]["message"]
    r = client.put("/llm/providers/acme-cloud", json={**moved, "api_key": KEY2})
    assert r.status_code == 200

    texts = [client.get("/llm/providers").text, r.text, caplog.text]
    rows = pg.conn.execute("SELECT config::text AS c FROM llm_providers").fetchall()
    texts += [x["c"] for x in rows]
    texts += [str(e["detail"]) for e in events.recent(pg.conn)]
    for t in texts:
        assert KEY not in t and KEY2 not in t


def test_invalid_bodies_are_refused_without_echoing_them(client):
    r = client.post("/llm/providers", json={**body(), "api_key": KEY, "extra": 1})
    assert r.status_code == 422 and KEY not in r.text
    r = client.post("/llm/providers", json=body(kind="azure_openai"))
    assert r.status_code == 422 and "azure" in r.json()["error"]["message"]
    r = client.post("/llm/providers", json={**body(), "api_key": "a\nb"})
    assert r.status_code == 422


def test_endpoint_change_clears_the_probe(client, monkeypatch):
    create(client)
    probe_ok(client, monkeypatch, "acme-cloud")
    assert client.get("/llm/providers").json()["providers"][0]["probe"]["ok"]
    upd = body(model="model-b", expected_version=1)
    upd.pop("id")
    r = client.put("/llm/providers/acme-cloud", json=upd)
    assert r.status_code == 200 and r.json()["probe"] is None


def test_probe_failure_and_kill_switch(client, pg, monkeypatch):
    create(client)
    monkeypatch.setattr(
        llm_api,
        "probe",
        lambda *a, **k: ProbeResult(ok=False, mode=None, tries=[], latency_ms=1, usage=Usage()),
    )
    r = client.post("/llm/providers/acme-cloud/test")
    assert r.status_code == 200 and not r.json()["ok"]
    pg.set_kill_switch(True)
    assert client.post("/llm/providers/acme-cloud/test").status_code == 409
    assert client.post("/llm/providers/missing/test").status_code == 404


def test_default_provider_can_be_tested_but_not_stored(client, pg, monkeypatch):
    monkeypatch.setattr(llm_api, "probe", passing)
    values = {"base_url": "https://llm.example.com/v1", "model": "m"}
    SettingsService(pg.conn, {}).set(LlmSettings, PLATFORM, values, "t")
    r = client.post("/llm/providers/default/test")
    assert r.status_code == 200 and r.json()["ok"], r.text
    assert pg.conn.execute("SELECT count(*) AS n FROM llm_providers").fetchone()["n"] == 0
    pg.conn.execute("DELETE FROM settings_groups WHERE grp = 'llm'")


# --- agents ----------------------------------------------------------------------------------


def test_an_untested_provider_cannot_be_assigned(client, monkeypatch):
    create(client)
    r = client.put("/llm/agents/profiler", json={"primary": "acme-cloud", "expected_version": 0})
    assert r.status_code == 422 and "Test this provider" in r.json()["error"]["message"]
    probe_ok(client, monkeypatch, "acme-cloud")
    r = client.put("/llm/agents/profiler", json={"primary": "acme-cloud", "expected_version": 0})
    assert r.status_code == 200 and r.json()["version"] == 1
    # replay of the same create is a conflict, a stale version too
    again = {"primary": "acme-cloud", "expected_version": 0}
    assert client.put("/llm/agents/profiler", json=again).status_code == 409
    stale = {"primary": "acme-cloud", "expected_version": 7}
    assert client.put("/llm/agents/profiler", json=stale).status_code == 409


def test_assignment_refusals(client, monkeypatch):
    create(client)
    probe_ok(client, monkeypatch, "acme-cloud")
    same = {"primary": "acme-cloud", "fallback": "acme-cloud", "expected_version": 0}
    assert client.put("/llm/agents/profiler", json=same).status_code == 422
    unknown = {"primary": "ghost", "expected_version": 0}
    assert client.put("/llm/agents/profiler", json=unknown).status_code == 422
    ok = {"primary": "acme-cloud", "expected_version": 0}
    assert client.put("/llm/agents/nobody", json=ok).status_code == 404
    assert client.put("/llm/agents/profiler", json={**ok, "x": 1}).status_code == 422


def test_delete_in_use_is_refused_and_the_key_is_destroyed(client, pg, monkeypatch, app):
    create(client, api_key=KEY)
    create(client, "acme-local", hosting="on_prem")
    probe_ok(client, monkeypatch, "acme-cloud")
    client.put("/llm/agents/extraction", json={"primary": "acme-cloud", "expected_version": 0})
    r = client.delete("/llm/providers/acme-cloud")
    assert r.status_code == 409 and "extraction" in r.json()["error"]["message"]
    assert client.delete("/llm/providers/acme-local").status_code == 204
    assert client.delete("/llm/providers/acme-local").status_code == 404  # replay
    assert client.post("/llm/providers/acme-local/test").status_code == 404
    # the key's vault row is overwritten when its provider goes
    ref = pg.conn.execute("SELECT api_key_secret FROM llm_providers WHERE id = 'acme-cloud'")
    secret = str(ref.fetchone()["api_key_secret"])
    client.put("/llm/agents/extraction", json={"primary": "acme-cloud", "expected_version": 0})
    pg.conn.execute("DELETE FROM llm_assignments")
    assert client.delete("/llm/providers/acme-cloud").status_code == 204
    from parsemaxxing.secrets import Vault

    with Vault(pg.conn, app.state.kek()).use(secret, PLATFORM) as plain:
        assert plain.text() != KEY
    kinds = [e["event"] for e in events.recent(pg.conn)]
    assert {"llm_provider_create", "llm_provider_delete", "llm_assign", "llm_provider_test"} <= set(
        kinds
    )


def test_blocked_by_names_the_scope_and_the_hosted_provider(client, pg):
    no_hosted(pg)
    agents = client.get("/llm/agents").json()["agents"]
    profiler = next(a for a in agents if a["agent"] == "profiler")
    assert profiler["blocked_by"] == [{"environment": "", "client": "", "provider": "default"}]


# --- runs and usage --------------------------------------------------------------------------


def test_a_run_whose_policy_forbids_hosted_models_cannot_start(client, pg):
    no_hosted(pg)
    r = upload(client)
    assert r.status_code == 409
    msg = r.json()["error"]["message"]
    assert "profiler" in msg and "default" in msg and "hosted" in msg
    assert pg.conn.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"] == 0


def test_a_run_with_an_unassigned_agent_cannot_start(client, monkeypatch, pg):
    create(client, "acme-local", hosting="on_prem")
    r = upload(client)
    assert r.status_code == 409 and "no provider assigned" in r.json()["error"]["message"]
    probe_ok(client, monkeypatch, "acme-local")
    for agent in ("profiler", "index_time", "extraction", "cim_mapper"):
        ok = {"primary": "acme-local", "expected_version": 0}
        assert client.put(f"/llm/agents/{agent}", json=ok).status_code == 200
    no_hosted(pg)  # on-prem only: still allowed
    assert upload(client).status_code == 201


def test_usage(client, pg):
    pg.enqueue("cost0001", "c:1", "a" * 64, "/x", {})
    pg.add_cost("cost0001", 0.25)
    pg.add_tokens("cost0001", 100)
    u = client.get("/llm/usage").json()
    assert u["cost_today_usd"] == pytest.approx(0.25) and u["tokens_today"] == 100
    assert u["daily_cost_cap_usd"] == 50.0 and u["kill_switch"] is False
    assert u["budget_hits_7d"] == 0
    assert client.get("/runs/cost0001").json()["cost_usd"] == pytest.approx(0.25)


def test_viewer_reads_but_cannot_write(app, pg):
    with api_client(app) as c:
        sign_in(c, pg.conn, "viewer1", "viewer")
        for path in ("/llm/providers", "/llm/agents", "/llm/usage", "/llm/presets"):
            assert c.get(path).status_code == 200, path
        assert c.post("/llm/providers", json=body()).status_code == 403
        assert c.delete("/llm/providers/acme-cloud").status_code == 403


def test_update_with_a_different_id_in_the_body_is_refused(client):
    create(client)
    upd = {**body(), "expected_version": 1}
    assert client.put("/llm/providers/acme-cloud", json=upd).status_code == 200  # same id
    upd = {**body("acme-other"), "expected_version": 2}
    r = client.put("/llm/providers/acme-cloud", json=upd)
    assert r.status_code == 422 and "id cannot change" in r.json()["error"]["message"]


def test_default_is_assignable_only_while_the_registry_is_empty(client, monkeypatch):
    v1 = {"primary": "default", "expected_version": 0}
    r = client.put("/llm/agents/profiler", json=v1)
    assert r.status_code == 200 and r.json()["primary"] == "default"
    create(client)
    r = client.put("/llm/agents/profiler", json=v1)
    assert r.status_code == 422 and "unknown provider default" in r.json()["error"]["message"]


# --- appsec fixes: any forbidding scope, untested providers, audit detail, probe budgets -----


def test_an_environment_that_forbids_hosted_models_blocks_the_run(client, pg):
    """H1: the platform allows hosted models but environment lab does not: until jobs carry a
    scope (Phase 17), any forbidding scope refuses (fail closed)."""
    SettingsService(pg.conn, {}).set(
        DataPolicySettings, Scope("lab"), {"hosted_models_allowed": False}, "t"
    )
    r = upload(client)
    assert r.status_code == 409
    msg = r.json()["error"]["message"]
    assert "environment lab" in msg and "Settings → Data policies" in msg and "on-prem" in msg


def test_a_provider_whose_test_was_cleared_cannot_start_a_run(client, monkeypatch, pg):
    """L4: an assigned provider without a passing probe refuses the start."""
    create(client, "acme-local", hosting="on_prem")
    probe_ok(client, monkeypatch, "acme-local")
    for agent in ("profiler", "index_time", "extraction", "cim_mapper"):
        client.put(f"/llm/agents/{agent}", json={"primary": "acme-local", "expected_version": 0})
    assert upload(client).status_code == 201
    pg.conn.execute("UPDATE llm_providers SET probe = NULL")
    r = upload(client)
    assert r.status_code == 409 and "has not passed a test" in r.json()["error"]["message"]


def test_provider_audit_records_fields_and_endpoints_never_the_key(client, pg):
    """L2"""
    create(client, api_key=KEY)
    upd = {**body(name="n2", hosting="on_prem"), "expected_version": 1}
    upd |= {"base_url": "https://other.example.com/v1", "api_key": KEY2}
    assert client.put("/llm/providers/acme-cloud", json=upd).status_code == 200
    rows = {e["event"]: e["detail"] for e in events.recent(pg.conn)}
    created, updated = rows["llm_provider_create"], rows["llm_provider_update"]
    assert created["hosting"] == "hosted" and "model" in created["fields"]
    assert updated["base_url"] == {
        "old": "https://llm.example.com/v1",
        "new": "https://other.example.com/v1",
    }
    assert updated["hosting"] == {"old": "hosted", "new": "on_prem"}
    assert set(updated["fields"]) == {"name", "base_url", "hosting"}
    assert KEY not in str(rows) and KEY2 not in str(rows)


def test_the_probe_counts_against_the_day_and_stops_at_the_caps(client, pg, monkeypatch):
    """L1"""
    create(client)
    probe_ok(client, monkeypatch, "acme-cloud")
    assert pg.tokens_today() == 15 and pg.cost_today() == pytest.approx(0.0001)
    SettingsService(pg.conn, {}).set(RunSettings, PLATFORM, {"daily_cost_cap_usd": 0.01}, "t")
    pg.add_day_usage(0, 1.0)
    r = client.post("/llm/providers/acme-cloud/test")
    assert r.status_code == 409 and "cost cap" in r.json()["error"]["message"]
    pg.conn.execute("DELETE FROM settings_groups WHERE grp = 'run'")


def test_hosted_models_are_forbidden_by_default_and_the_checklist_says_so(client, pg):
    """M4: no stored policy means hosted models are not allowed."""
    pg.conn.execute("DELETE FROM settings_groups WHERE grp = 'data_policy'")
    policy = SettingsService(pg.conn, {}).get(DataPolicySettings, PLATFORM)
    assert policy.hosted_models_allowed is False
    r = upload(client)
    assert r.status_code == 409 and "platform data policy" in r.json()["error"]["message"]
    items = {i["id"]: i for i in client.get("/setup/status").json()["items"]}
    item = items["data_policy"]
    assert not item["done"] and "Settings → Data policies" in item["reason"]
    SettingsService(pg.conn, {}).set(
        DataPolicySettings, PLATFORM, {"hosted_models_allowed": True}, "t"
    )
    items = {i["id"]: i for i in client.get("/setup/status").json()["items"]}
    assert items["data_policy"]["done"]


def test_an_http_v1_provider_is_refused_with_a_way_out(pg, pg_dsn, tmp_path):
    """The v1 provider is hosted (never relabelled) and hosted needs https: an http base URL
    refuses the run and the listing says what to do."""
    s = dataclasses.replace(
        settings(tmp_path), runs_dir=tmp_path / "runs", llm_base_url="http://192.0.2.10:8000/v1"
    )
    app = api.create_app(s, dsn=pg_dsn, migrate=True, kek=Kek(os.urandom(32)))
    SettingsService(pg.conn, {}).set(
        LlmSettings, PLATFORM, {"base_url": "http://192.0.2.10:8000/v1", "model": "m"}, "t"
    )
    try:
        with api_client(app) as c:
            sign_in(c, pg.conn, "admin1")
            r = upload(c)
            assert r.status_code == 409 and "uses http://" in r.json()["error"]["message"]
            assert "on-prem provider" in r.json()["error"]["message"]
            row = c.get("/llm/providers").json()["providers"][0]
            assert row["hosting"] == "hosted" and "uses http://" in row["problem"]
            r = c.post("/llm/providers/default/test")
            assert r.status_code == 409 and "uses http://" in r.json()["error"]["message"]
            pg.conn.execute("DELETE FROM settings_groups WHERE grp = 'data_policy'")
            items = {i["id"]: i for i in c.get("/setup/status").json()["items"]}
            assert not items["data_policy"]["done"]  # hosted v1 under the default policy
    finally:
        pg.conn.execute("DELETE FROM settings_groups WHERE grp = 'llm'")
