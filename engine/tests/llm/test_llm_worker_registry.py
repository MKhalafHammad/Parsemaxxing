"""Phase 16 through the worker with the real provider registry (PostgreSQL): two provider
kinds end to end, egress bypass attempts (provider made hosted after queueing, a race past the
claim check, a hosted fallback, an unreadable registry), cost per call for primary and
fallback, daily and per-run cost caps across providers, and a key echoed by the SDK. The SDK
clients are fakes injected where the client would build them; Splunk is faked."""

import dataclasses
import hashlib
import json
import logging
import shutil

import anthropic
import httpx
import openai
import pytest
from conftest import FIXTURES, PROFILE, FakeSplunk, completion, proposal, settings, vpn_events
from test_llm_client import KEY, REQ, FakeAnthropic, FakeOpenAI

from parsemaxxing.ledger import store as db
from parsemaxxing.llm import client as llm_client
from parsemaxxing.orchestrator import providers
from parsemaxxing.orchestrator import worker as worker_mod
from parsemaxxing.settings import PLATFORM, DataPolicySettings, SettingsService

PROBED = {"ok": True, "mode": "json_schema", "tries": [], "latency_ms": 1, "usage": {}}


@pytest.fixture
def env(pg, pg_dsn, tmp_path):
    work = tmp_path / "in"
    work.mkdir()
    for n in ("acme_vpn.json", "acme_vpn.manifest.json"):
        shutil.copy(FIXTURES / n, work / n)
    pkgs = tmp_path / "packages"
    pkgs.mkdir(mode=0o755)
    s = dataclasses.replace(
        settings(tmp_path), packages_dir=pkgs, runs_dir=tmp_path / "runs", dsn=pg_dsn
    )
    return pg, s, work / "acme_vpn.json"


@pytest.fixture
def fakes(monkeypatch):
    """provider id -> fake SDK client; the registry-built LLMClient gets these instead of
    building a real SDK client (so no key is opened and nothing leaves the process)."""
    table: dict = {}

    def build(provider, _open_key, **_kw):
        return table[provider.id]

    monkeypatch.setattr(llm_client, "build_sdk_client", build)
    return table


def add(pg, pid, kind="openai_compatible", hosting="on_prem", price=0.0):
    config = {
        "name": pid,
        "kind": kind,
        "base_url": "https://llm.example.com/v1",
        "model": f"m-{pid}",
        "hosting": hosting,
        "price_in_per_mtok": price,
        "price_out_per_mtok": price,
    }
    pg.conn.execute(
        "INSERT INTO llm_providers (id, config, probe, created_by, updated_by)"
        " VALUES (%s, %s, %s, 't', 't')",
        (pid, db.Jsonb(config), db.Jsonb(PROBED)),
    )


def assign(pg, routes: dict[str, tuple[str, str | None]]):
    for agent in providers.BUILT:
        primary, fallback = routes.get(agent, routes["*"])
        pg.conn.execute(
            "INSERT INTO llm_assignments (agent, primary_provider, fallback_provider, updated_by)"
            " VALUES (%s, %s, %s, 't')",
            (agent, primary, fallback),
        )


def no_hosted(pg):
    SettingsService(pg.conn, {}).set(
        DataPolicySettings, PLATFORM, {"hosted_models_allowed": False}, "t"
    )


def worker(s, splunk=None):
    """A worker whose LLM client comes from the registry (the production factory)."""
    w = worker_mod.Worker(s, "w1", out=lambda _: None, splunk=splunk or FakeSplunk([]))
    w.environ = {}  # the test's data policy, not the developer's shell
    w.stages = ("index-time",)
    return w


def calls(pg, job):
    return [e["data"] for e in pg.events(job) if e["event"] == "llm_call"]


def enqueue(pg, job, sample):
    pg.enqueue(
        job,
        f"k:{job}",
        hashlib.sha256(job.encode()).hexdigest(),
        str(sample),
        {"auto_approve": True},
    )


# --- acceptance: two kinds through the worker and the registry ------------------------------


def test_two_kinds_from_the_registry_run_the_fixture(env, fakes, manifest):
    pg, s, sample = env
    add(pg, "acme-anth", "anthropic", "hosted", price=10.0)
    add(pg, "acme-oai", price=20.0)
    assign(pg, {"profiler": ("acme-anth", None), "*": ("acme-oai", None)})
    fakes["acme-anth"] = FakeAnthropic([PROFILE])
    fakes["acme-oai"] = FakeOpenAI([proposal()])
    enqueue(pg, "two00001", sample)
    assert worker(s, FakeSplunk([vpn_events(manifest)])).once()
    assert pg.get("two00001")["status"] == "done"
    got = calls(pg, "two00001")
    assert [(c["agent"], c["provider"], c["model"], c["outcome"]) for c in got] == [
        ("profiler", "acme-anth", "m-acme-anth", "ok"),
        ("index_time", "acme-oai", "m-acme-oai", "ok"),
    ]
    assert got[0]["cost_usd"] == pytest.approx(100 * 10 / 1e6)  # 40 + 60 tokens
    assert got[1]["cost_usd"] == pytest.approx(100 * 20 / 1e6)  # 50 + 50 tokens
    assert float(pg.get("two00001")["cost_usd"]) == pytest.approx(0.003)
    assert pg.cost_today() == pytest.approx(0.003)


def test_primary_and_fallback_calls_are_both_in_the_ledger(env, fakes, manifest):
    pg, s, sample = env
    add(pg, "acme-oai", price=1.0)
    add(pg, "acme-anth", "anthropic", price=2.0)
    assign(pg, {"*": ("acme-oai", "acme-anth")})
    fakes["acme-oai"] = FakeOpenAI([completion("not json", tokens=300), _down(), proposal()])
    fakes["acme-anth"] = FakeAnthropic([PROFILE])
    enqueue(pg, "fbk00001", sample)
    assert worker(s, FakeSplunk([vpn_events(manifest)])).once()
    assert pg.get("fbk00001")["status"] == "done"
    got = [(c["agent"], c["provider"], c["outcome"], c["cost_usd"]) for c in calls(pg, "fbk00001")]
    assert got == [
        ("profiler", "acme-oai", "bad_output", pytest.approx(300 / 1e6)),  # billed, retried
        ("profiler", "acme-oai", "infra_error", 0.0),
        ("profiler", "acme-anth", "ok", pytest.approx(200 / 1e6)),
        ("index_time", "acme-oai", "ok", pytest.approx(100 / 1e6)),
    ]
    assert float(pg.get("fbk00001")["cost_usd"]) == pytest.approx(600 / 1e6)


def test_bad_output_from_the_primary_never_reaches_the_fallback(env, fakes):
    pg, s, sample = env
    add(pg, "acme-oai")
    add(pg, "acme-anth", "anthropic")
    assign(pg, {"*": ("acme-oai", "acme-anth")})
    fakes["acme-oai"] = FakeOpenAI([completion("not json")] * 3)
    fakes["acme-anth"] = FakeAnthropic([PROFILE])
    enqueue(pg, "bad00001", sample)
    assert worker(s).once()
    assert pg.get("bad00001")["status"] == "error"
    assert fakes["acme-anth"].requests == []
    assert [c["outcome"] for c in calls(pg, "bad00001")] == ["bad_output"] * 3


# --- egress bypass attempts -----------------------------------------------------------------


def test_a_provider_made_hosted_after_queueing_is_refused_at_claim(env, fakes):
    pg, s, sample = env
    add(pg, "acme-local")
    assign(pg, {"*": ("acme-local", None)})
    no_hosted(pg)
    assert providers.start_refusal(pg.conn, s, {}) is None  # what the API saw at upload
    enqueue(pg, "flp00001", sample)
    pg.conn.execute('UPDATE llm_providers SET config = config || \'{"hosting": "hosted"}\'::jsonb')
    fakes["acme-local"] = FakeOpenAI([PROFILE])
    assert worker(s).once()
    row = pg.get("flp00001")
    assert row["status"] == "error" and "acme-local is hosted" in row["record"]["error"]
    assert fakes["acme-local"].requests == [] and calls(pg, "flp00001") == []


def test_a_race_past_the_claim_check_is_still_refused_before_sending(env, fakes, monkeypatch):
    """The claim-time check passed, then the provider became hosted: the client built for the
    run refuses at the choke point; nothing is sent."""
    pg, s, sample = env
    add(pg, "acme-cloud", hosting="hosted")
    assign(pg, {"*": ("acme-cloud", None)})
    no_hosted(pg)
    monkeypatch.setattr(providers, "start_refusal", lambda *_a: None)
    fakes["acme-cloud"] = FakeOpenAI([PROFILE])
    enqueue(pg, "rce00001", sample)
    assert worker(s).once()
    row = pg.get("rce00001")
    assert row["status"] == "error" and "data policy refused" in row["record"]["error"]
    assert fakes["acme-cloud"].requests == []


def test_a_hosted_fallback_is_never_used_when_the_on_prem_primary_is_down(env, fakes):
    pg, s, sample = env
    add(pg, "acme-local")
    add(pg, "acme-cloud", "anthropic", hosting="hosted")
    assign(pg, {"*": ("acme-local", "acme-cloud")})
    no_hosted(pg)
    fakes["acme-local"] = FakeOpenAI([_down()] * 3)
    fakes["acme-cloud"] = FakeAnthropic([PROFILE])
    enqueue(pg, "hfb00001", sample)
    assert worker(s).once()
    row = pg.get("hfb00001")
    assert row["status"] == "error" and "unavailable" in row["record"]["error"]
    assert fakes["acme-cloud"].requests == []
    assert {c["provider"] for c in calls(pg, "hfb00001")} == {"acme-local"}


@pytest.mark.parametrize("broken", ["rows", "hosted_allowed"])
def test_an_unreadable_registry_or_policy_fails_closed(env, fakes, monkeypatch, broken):
    pg, s, sample = env
    add(pg, "acme-cloud", hosting="hosted")
    assign(pg, {"*": ("acme-cloud", None)})
    fakes["acme-cloud"] = FakeOpenAI([PROFILE])

    def fail(*_a, **_k):
        raise RuntimeError("registry unreadable")

    monkeypatch.setattr(providers, broken, fail)
    enqueue(pg, "unr00001", sample)
    assert worker(s).once()
    row = pg.get("unr00001")
    assert row["status"] == "error" and "could not be read" in row["record"]["error"]
    assert fakes["acme-cloud"].requests == []


def test_a_policy_that_cannot_be_read_when_the_client_is_built_fails_closed(
    env, fakes, monkeypatch
):
    """Past the claim check, the registry read for the run's client fails: the job ends,
    nothing is sent (never a fallback to the v1 provider)."""
    pg, s, sample = env
    add(pg, "acme-cloud", hosting="hosted")
    assign(pg, {"*": ("acme-cloud", None)})
    fakes["acme-cloud"] = FakeOpenAI([PROFILE])
    monkeypatch.setattr(providers, "start_refusal", lambda *_a: None)

    def fail(*_a, **_k):
        raise RuntimeError("policy unreadable")

    monkeypatch.setattr(providers, "hosted_allowed", fail)
    enqueue(pg, "unr00002", sample)
    assert worker(s).once()
    assert pg.get("unr00002")["status"] == "error"
    assert fakes["acme-cloud"].requests == []


# --- budgets across two providers (LLM10) ---------------------------------------------------


def test_the_daily_cost_cap_spans_providers(env, fakes):
    """Spend on one provider stops the next call on another provider the same day."""
    pg, s, sample = env
    add(pg, "acme-anth", "anthropic", price=10_000.0)  # 100 tokens: 1.0 USD
    add(pg, "acme-oai")
    assign(pg, {"profiler": ("acme-anth", None), "*": ("acme-oai", None)})
    fakes["acme-anth"] = FakeAnthropic([PROFILE])
    fakes["acme-oai"] = FakeOpenAI([proposal()])
    enqueue(pg, "day00001", sample)
    w = worker(dataclasses.replace(s, daily_cost_cap_usd=0.5))
    assert w.once()
    assert fakes["acme-oai"].requests == []
    assert pg.get("day00001")["status"] != "done"
    assert [c["provider"] for c in calls(pg, "day00001")] == ["acme-anth"]
    enqueue(pg, "day00002", sample)
    assert w.once() is False  # nothing more is claimed today


def test_the_run_cost_cap_spans_providers(env, fakes):
    pg, s, sample = env
    add(pg, "acme-anth", "anthropic", price=10_000.0)
    add(pg, "acme-oai")
    assign(pg, {"profiler": ("acme-anth", None), "*": ("acme-oai", None)})
    fakes["acme-anth"] = FakeAnthropic([PROFILE])
    fakes["acme-oai"] = FakeOpenAI([proposal()])
    enqueue(pg, "run00001", sample)
    assert worker(dataclasses.replace(s, run_cost_cap_usd=0.5)).once()
    row = pg.get("run00001")
    assert row["status"] == "error" and "run cost cap reached" in row["record"]["error"]
    assert fakes["acme-oai"].requests == []


# --- the key in an SDK error body -----------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "error"),
    [
        ("openai_compatible", openai.AuthenticationError),
        ("anthropic", anthropic.AuthenticationError),
        ("anthropic", anthropic.InternalServerError),
    ],
)
def test_an_echoed_key_never_reaches_the_ledger_the_job_or_the_logs(
    env, fakes, caplog, kind, error
):
    pg, s, sample = env
    add(pg, "acme-x", kind)
    assign(pg, {"*": ("acme-x", None)})
    code = 500 if error is anthropic.InternalServerError else 401
    resp = httpx.Response(code, request=REQ, text=json.dumps({"echo": KEY}))
    boom = error(f"Incorrect API key provided: {KEY}", response=resp, body={"key": KEY})
    fakes["acme-x"] = (FakeAnthropic if kind == "anthropic" else FakeOpenAI)([boom] * 3)
    enqueue(pg, "key00001", sample)
    out: list[str] = []
    w = worker(s)
    w.out = out.append
    with caplog.at_level(logging.DEBUG):
        assert w.once()
    row = pg.get("key00001")
    assert row["status"] == "error"
    texts = [json.dumps(row["record"], default=str), caplog.text, *out]
    texts += [json.dumps(e["data"], default=str) for e in pg.events("key00001")]
    texts += [r["t"] for r in pg.conn.execute("SELECT detail::text AS t FROM auth_events")]
    assert all(KEY not in t for t in texts)


def _down():
    return openai.APIConnectionError(request=REQ)
