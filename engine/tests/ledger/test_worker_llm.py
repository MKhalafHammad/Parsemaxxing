"""Phase 16 worker: egress at claim (fail closed), model errors as job messages, cost per call
in the ledger, the daily cost cap and per-provider slots. Fake model, fake Splunk."""

import dataclasses
import shutil
import threading
import time

import pytest
from conftest import FIXTURES, PROFILE, FakeSplunk, fake_llm, settings
from test_worker import make_worker

from parsemaxxing.ledger import store as db
from parsemaxxing.llm import Call, EgressRefused, ProviderError, Usage
from parsemaxxing.orchestrator import providers
from parsemaxxing.orchestrator.run import RunAborted
from parsemaxxing.settings import PLATFORM, DataPolicySettings, Scope, SettingsService


@pytest.fixture
def env(pg, pg_dsn, tmp_path):
    """As in test_worker: the VPN fixture and settings on the test database."""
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


def no_hosted(pg):
    SettingsService(pg.conn, {}).set(
        DataPolicySettings, PLATFORM, {"hosted_models_allowed": False}, "t"
    )


def add_provider(pg, pid, hosting, ok=True):
    pg.conn.execute(
        "INSERT INTO llm_providers (id, config, probe, created_by, updated_by)"
        " VALUES (%s, %s, %s, 't', 't')",
        (
            pid,
            db.Jsonb(
                {
                    "name": pid,
                    "kind": "openai_compatible",
                    "base_url": "https://llm.example.com/v1",
                    "model": f"m-{pid}",
                    "hosting": hosting,
                }
            ),
            db.Jsonb({"ok": ok, "mode": "json_schema", "tries": [], "latency_ms": 1, "usage": {}}),
        ),
    )


def assign(pg, primary, fallback=None):
    for agent in providers.BUILT:
        pg.conn.execute(
            "INSERT INTO llm_assignments (agent, primary_provider, fallback_provider, updated_by)"
            " VALUES (%s, %s, %s, 't')",
            (agent, primary, fallback),
        )


def test_a_hosted_job_under_an_on_prem_policy_ends_at_claim(env, tmp_path):
    pg, s, sample = env
    pg.enqueue("egr00001", "e:1", "1" * 64, str(sample), {"auto_approve": True})
    no_hosted(pg)  # set after the API check: the worker must refuse on its own
    llm = fake_llm(tmp_path, [])
    w = make_worker(s, "w1", FakeSplunk([]), llm)
    assert w.once()
    row = pg.get("egr00001")
    assert row["status"] == "error" and "hosted" in row["record"]["error"]
    assert "default" in row["record"]["error"] and not llm._client.requests
    events = [e["event"] for e in pg.events("egr00001")]
    assert "error" in events and "llm_call" not in events


def test_an_unreadable_policy_fails_closed(env, tmp_path, monkeypatch):
    pg, s, sample = env
    pg.enqueue("egr00002", "e:2", "2" * 64, str(sample), {"auto_approve": True})

    def broken(*_a):
        raise RuntimeError("db gone")

    monkeypatch.setattr(providers, "start_refusal", broken)
    w = make_worker(s, "w1", FakeSplunk([]), fake_llm(tmp_path, []))
    assert w.once()
    assert pg.get("egr00002")["status"] == "error"


def test_on_prem_primary_starts_and_a_hosted_fallback_is_skipped(env):
    pg, s, _ = env
    add_provider(pg, "local", "on_prem")
    add_provider(pg, "cloud", "hosted")
    assign(pg, "local", "cloud")
    no_hosted(pg)
    assert providers.start_refusal(pg.conn, s, {}) is None
    llm = providers.client(pg.conn, s, {}, lambda: None)
    assert [p.id for p in llm._route("profiler")] == ["local"]
    # the same assignment the other way round may not start
    pg.conn.execute(
        "UPDATE llm_assignments SET primary_provider = 'cloud', fallback_provider = 'local'"
    )
    assert "cloud" in providers.start_refusal(pg.conn, s, {})


def test_an_unassigned_built_agent_refuses_the_start(env):
    pg, s, _ = env
    add_provider(pg, "local", "on_prem")
    assert "no provider assigned" in providers.start_refusal(pg.conn, s, {})


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (EgressRefused("agent profiler: provider x is hosted; policy forbids"), "data policy"),
        (ProviderError("AuthenticationError (HTTP 401)"), "an admin must fix the provider"),
    ],
)
def test_model_errors_end_the_job_with_a_clear_message(env, tmp_path, error, says):
    pg, s, sample = env
    pg.enqueue("mer00001", "m:1", "3" * 64, str(sample), {"auto_approve": True})
    llm = fake_llm(tmp_path, [])

    def raise_it(*_a, **_k):
        raise error

    llm.structured = raise_it
    w = make_worker(s, "w1", FakeSplunk([]), llm)
    assert w.once()
    row = pg.get("mer00001")
    assert row["status"] == "error" and says in row["record"]["error"]
    assert str(error) in row["record"]["error"]


def test_each_model_call_is_in_the_ledger_with_its_cost(env, tmp_path):
    pg, s, sample = env
    pg.enqueue("cst00001", "c:1", "4" * 64, str(sample), {})
    w = make_worker(s, "w1", FakeSplunk([]), fake_llm(tmp_path, []))
    call = Call(
        agent="profiler",
        provider="cloud",
        model="m",
        mode="json_schema",
        usage=Usage(input_tokens=1000, output_tokens=500, cost_usd=0.125),
        latency_ms=42,
        outcome="ok",
    )
    w.record_call("cst00001", call)
    w.record_call("cst00001", call)
    data = [e["data"] for e in pg.events("cst00001") if e["event"] == "llm_call"]
    assert len(data) == 2 and data[0]["cost_usd"] == 0.125 and data[0]["provider"] == "cloud"
    assert set(data[0]) == {
        "agent",
        "provider",
        "model",
        "mode",
        "input_tokens",
        "output_tokens",
        "cost_usd",
        "latency_ms",
        "outcome",
    }  # no prompt, no reply
    assert float(pg.get("cst00001")["cost_usd"]) == pytest.approx(0.25)
    assert pg.cost_today() == pytest.approx(0.25)


def test_a_real_run_records_its_calls(env, tmp_path):
    pg, s, sample = env
    pg.enqueue("cst00002", "c:2", "5" * 64, str(sample), {})  # stops at profile review
    w = make_worker(s, "w1", FakeSplunk([]), fake_llm(tmp_path, [PROFILE]))
    assert w.once()
    calls = [e["data"] for e in pg.events("cst00002") if e["event"] == "llm_call"]
    assert [(c["agent"], c["outcome"]) for c in calls] == [("profiler", "ok")]


def test_the_daily_cost_cap_stops_claims_and_calls(env, tmp_path):
    pg, s, sample = env
    pg.enqueue("cap00001", "k:1", "6" * 64, str(sample), {"auto_approve": True})
    pg.add_cost("cap00001", 2.0)
    w = make_worker(
        dataclasses.replace(s, daily_cost_cap_usd=1.0), "w1", FakeSplunk([]), fake_llm(tmp_path, [])
    )
    assert w.once() is False and pg.get("cap00001")["status"] == "queued"
    with pytest.raises(RunAborted, match="daily cost cap"), w.model_call_guard():
        pass


def test_per_provider_slots_are_shared_across_connections(pg_dsn, pg):
    a, b = db.Store(db.connect(pg_dsn)), db.Store(db.connect(pg_dsn))
    entered = threading.Event()
    try:
        with a.llm_slot(10, "cloud", 1):
            # another provider is not held up
            with b.llm_slot(10, "local", 1):
                pass

            def wait() -> None:
                with b.llm_slot(10, "cloud", 1):
                    entered.set()

            t = threading.Thread(target=wait, daemon=True)
            t.start()
            time.sleep(1.2)
            assert not entered.is_set()  # cloud has one slot and a holds it
        t.join(timeout=5)
        assert entered.is_set()
    finally:
        a.conn.close()
        b.conn.close()


def test_an_environment_policy_refuses_at_claim_and_in_the_client(env, tmp_path):
    """H1: lab forbids hosted models while the platform allows them; the worker refuses the
    job and the client's choke point refuses a hosted call (fail closed)."""
    pg, s, sample = env
    SettingsService(pg.conn, {}).set(
        DataPolicySettings, Scope("lab"), {"hosted_models_allowed": False}, "t"
    )
    pg.enqueue("egr00003", "e:3", "7" * 64, str(sample), {"auto_approve": True})
    w = make_worker(s, "w1", FakeSplunk([]), fake_llm(tmp_path, []))
    assert w.once()
    row = pg.get("egr00003")
    assert row["status"] == "error" and "environment lab" in row["record"]["error"]
    llm = providers.client(pg.conn, s, {}, lambda: None)
    assert llm.hosted_allowed is False
    with pytest.raises(EgressRefused):
        llm._outgoing(llm.providers["default"], [])


def test_an_untested_fallback_that_would_be_used_refuses_the_start(env):
    """L4: a hosted fallback is skipped under an on-prem policy, so its probe does not matter;
    an allowed fallback without a passing test refuses."""
    pg, s, _ = env
    add_provider(pg, "local", "on_prem")
    add_provider(pg, "local2", "on_prem", ok=False)
    assign(pg, "local", "local2")
    msg = providers.start_refusal(pg.conn, s, {})
    assert "local2 has not passed a test" in msg


def test_a_resumed_job_keeps_its_spend(env, tmp_path):
    """M3: the run ceilings count what earlier claims spent."""
    pg, s, sample = env
    pg.enqueue("res00002", "r:2", "8" * 64, str(sample), {})
    pg.add_tokens("res00002", 700)
    pg.add_cost("res00002", 0.5)
    llm = fake_llm(tmp_path, [PROFILE])
    w = make_worker(s, "w1", FakeSplunk([]), llm)
    assert w.once()
    assert llm.used >= 800 and llm.cost == pytest.approx(0.5)


def test_a_resumed_job_over_its_cost_cap_ends(env, tmp_path):
    pg, s, sample = env
    pg.enqueue("res00003", "r:3", "9" * 64, str(sample), {})
    pg.add_cost("res00003", s.run_cost_cap_usd + 1)
    llm = fake_llm(tmp_path, [PROFILE])
    w = make_worker(s, "w1", FakeSplunk([]), llm)
    assert w.once()
    row = pg.get("res00003")
    assert row["status"] == "error" and "run cost cap reached" in row["record"]["error"]
    assert not llm._client.requests
