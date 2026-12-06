"""Phase 16 API, adversarial: egress at upload with registry providers (hosted primary, a
provider edited to hosted after assignment, a hosted fallback), the role matrix on every
/llm write (viewer and admin API token), and a provider key echoed by the SDK during the probe
never reaching a response, the stored probe, auth_events or the logs."""

import dataclasses
import importlib
import json
import logging
import os
from types import SimpleNamespace

import httpx
import openai
import pytest
from conftest import api_client, settings, sign_in
from test_llm_api import KEY, body, create, no_hosted, probe_ok, upload
from test_shell import _admin_token

from parsemaxxing.api import app as api
from parsemaxxing.api import llm_api
from parsemaxxing.auth.policy import route_policies
from parsemaxxing.secrets import Kek

probe_mod = importlib.import_module("parsemaxxing.llm.probe")  # the package exports a function


@pytest.fixture
def app(pg, pg_dsn, tmp_path):
    s = dataclasses.replace(settings(tmp_path), runs_dir=tmp_path / "runs")
    return api.create_app(s, dsn=pg_dsn, migrate=True, kek=Kek(os.urandom(32)))


@pytest.fixture
def client(app, pg):
    with api_client(app) as c:
        sign_in(c, pg.conn, "admin1")
        yield c


WRITES = {
    ("POST", "/llm/providers"): body("acme-new"),
    ("PUT", "/llm/providers/{provider_id}"): {**body(), "expected_version": 1},
    ("DELETE", "/llm/providers/{provider_id}"): None,
    ("POST", "/llm/providers/{provider_id}/test"): None,
    ("PUT", "/llm/agents/{agent}"): {"primary": "acme-cloud", "expected_version": 0},
}


def assign_all(client, pid):
    for agent in ("profiler", "index_time", "extraction", "cim_mapper"):
        r = client.put(f"/llm/agents/{agent}", json={"primary": pid, "expected_version": 0})
        assert r.status_code == 200, r.text


def jobs(pg) -> int:
    return pg.conn.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"]


# --- egress at upload ------------------------------------------------------------------------


def test_a_hosted_registry_provider_cannot_start_a_no_hosted_run(client, pg, monkeypatch):
    create(client, "acme-cloud", hosting="hosted")
    probe_ok(client, monkeypatch, "acme-cloud")
    assign_all(client, "acme-cloud")
    no_hosted(pg)
    r = upload(client)
    assert r.status_code == 409 and "acme-cloud" in r.json()["error"]["message"]
    assert jobs(pg) == 0


def test_editing_a_provider_to_hosted_closes_the_upload(client, pg, monkeypatch):
    create(client, "acme-local", hosting="on_prem")
    probe_ok(client, monkeypatch, "acme-local")
    assign_all(client, "acme-local")
    no_hosted(pg)
    assert upload(client).status_code == 201
    upd = {**body("acme-local", hosting="hosted"), "expected_version": 1}
    r = client.put("/llm/providers/acme-local", json=upd)
    assert r.status_code == 200 and r.json()["hosting"] == "hosted"
    agents = client.get("/llm/agents").json()["agents"]
    assert all(a["blocked_by"] for a in agents if a["built"])
    r = upload(client)  # refused before the duplicate check
    assert r.status_code == 409 and "acme-local" in r.json()["error"]["message"]
    assert jobs(pg) == 1


def test_a_hosted_fallback_does_not_block_and_is_named_in_blocked_by(client, pg, monkeypatch):
    create(client, "acme-local", hosting="on_prem")
    create(client, "acme-cloud", hosting="hosted")
    probe_ok(client, monkeypatch, "acme-local")
    probe_ok(client, monkeypatch, "acme-cloud")
    for agent in ("profiler", "index_time", "extraction", "cim_mapper"):
        b = {"primary": "acme-local", "fallback": "acme-cloud", "expected_version": 0}
        assert client.put(f"/llm/agents/{agent}", json=b).status_code == 200
    no_hosted(pg)
    assert upload(client).status_code == 201
    profiler = next(
        a for a in client.get("/llm/agents").json()["agents"] if a["agent"] == "profiler"
    )
    assert profiler["blocked_by"] == [{"environment": "", "client": "", "provider": "acme-cloud"}]


# --- role matrix -----------------------------------------------------------------------------


def test_every_llm_write_is_listed_here(app):
    """A new /llm write route must be added to WRITES (and so to the matrix below)."""
    routes = {k for k in route_policies(app) if k[1].startswith("/llm") and k[0] != "GET"}
    assert routes == set(WRITES)


def _path(path: str) -> str:
    return path.replace("{provider_id}", "acme-cloud").replace("{agent}", "profiler")


def _state(pg) -> str:
    rows = pg.conn.execute(
        "SELECT (SELECT json_agg(p ORDER BY id) FROM llm_providers p)::text AS p,"
        " (SELECT json_agg(a ORDER BY agent) FROM llm_assignments a)::text AS a"
    ).fetchone()
    return json.dumps(rows)


def test_viewers_get_403_on_every_llm_write_and_nothing_changes(app, client, pg, monkeypatch):
    create(client, "acme-cloud", api_key=KEY)
    probe_ok(client, monkeypatch, "acme-cloud")
    before = _state(pg)
    with api_client(app) as v:
        sign_in(v, pg.conn, "viewer1", "viewer")
        for (method, path), b in WRITES.items():
            r = v.request(method, _path(path), json=b)
            assert r.status_code == 403, (method, path, r.status_code)
    assert _state(pg) == before


def test_an_admin_api_token_reads_but_never_writes_llm(app, client, pg, monkeypatch):
    admin = sign_in(api_client(app), pg.conn, "admin2")
    create(client, "acme-cloud", api_key=KEY)
    probe_ok(client, monkeypatch, "acme-cloud")
    before = _state(pg)
    raw = _admin_token(app, pg, SimpleNamespace(user=admin))
    with api_client(app) as t:
        t.headers.pop("origin")  # the CLI sends no Origin and no cookie
        t.headers["Authorization"] = f"Bearer {raw}"
        for path in ("/llm/providers", "/llm/agents", "/llm/usage", "/llm/presets"):
            assert t.get(path).status_code == 200, path
        for (method, path), b in WRITES.items():
            r = t.request(method, _path(path), json=b)
            assert r.status_code == 403, (method, path, r.status_code)
    assert _state(pg) == before


# --- a key echoed by the provider during the probe -------------------------------------------


class Echoing:
    """An SDK client whose error message, body and response text echo the key it was built
    with (some gateways do)."""

    def __init__(self, key: str):
        req = httpx.Request("POST", "https://llm.example.com/v1/chat/completions")
        resp = httpx.Response(401, request=req, text=json.dumps({"key": key}))
        self.err = openai.AuthenticationError(
            f"Incorrect API key provided: {key}", response=resp, body={"key": key}
        )
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **_kw):
        raise self.err


def test_a_key_echoed_during_the_probe_never_surfaces(client, pg, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    create(client, "acme-cloud", api_key=KEY)
    built = []

    def build(provider, open_key, **_kw):
        with open_key(provider.api_key_secret) as key:  # the real vault path
            built.append(key == KEY)
            return Echoing(key)

    monkeypatch.setattr(llm_api, "probe", probe_mod.probe)
    monkeypatch.setattr(probe_mod, "build_sdk_client", build)
    r = client.post("/llm/providers/acme-cloud/test")
    assert r.status_code == 200 and built == [True]
    result = r.json()
    assert not result["ok"] and all("HTTP 401" in t["error"] for t in result["tries"])
    stored = pg.conn.execute("SELECT probe::text AS t FROM llm_providers").fetchone()["t"]
    audit = [x["t"] for x in pg.conn.execute("SELECT detail::text AS t FROM auth_events")]
    reads = [client.get(p).text for p in ("/llm/providers", "/llm/agents", "/llm/usage")]
    for text in (r.text, stored, caplog.text, *audit, *reads):
        assert KEY not in text


@pytest.mark.parametrize("field", ["name", "model"])
def test_provider_text_with_markup_is_stored_as_data(client, field):
    """Name and model are free text shown in the UI (escaped there; web/e2e/xss.spec.ts):
    the API keeps them verbatim and never interprets them."""
    attack = '<img src=x onerror="alert(1)">'
    r = client.post("/llm/providers", json=body("acme-xss", **{field: attack}))
    assert r.status_code == 201 and r.json()[field] == attack
