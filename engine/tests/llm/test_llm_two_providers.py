"""Phase 16 acceptance and adversarial cases on the client: two provider kinds pass the probe and
run the synthetic fixture through the orchestrator; fallback only on infra; per-run cost cap
across providers; a key echoed in an SDK error body never surfaces. Fake SDK clients only."""

import logging
import shutil

import anthropic
import httpx
import openai
import pytest
from conftest import FIXTURES, PROFILE, FakeSplunk, completion, proposal, settings, vpn_events
from test_llm_client import KEY, REQ, FakeAnthropic, FakeOpenAI, provider, status_error

from parsemaxxing.agents.profiler import LogProfile
from parsemaxxing.llm import (
    AGENTS,
    Assignment,
    BadOutput,
    CostCeilingExceeded,
    InfraError,
    LLMClient,
    ProviderError,
    probe,
)
from parsemaxxing.orchestrator.run import run

OK = {"status": "ok", "number": 7}


def never(_name):
    raise AssertionError("an injected SDK client needs no key")


def two_kinds(**prices):
    anth = provider("acme-anth", kind="anthropic", **prices)
    oai = provider("acme-oai", kind="openai_compatible", **prices)
    return anth, oai


def routed(tmp_path, pairs, routes, **kw) -> LLMClient:
    """pairs: {id: (Provider, fake)}; routes: {agent: (primary, fallback)}, the rest on the
    first route's primary."""
    first = next(iter(routes.values()))
    return LLMClient(
        settings(tmp_path),
        providers=[p for p, _ in pairs.values()],
        assignments=[
            Assignment(agent=a, primary=routes.get(a, first)[0], fallback=routes.get(a, first)[1])
            for a in AGENTS
        ],
        sdk_clients={pid: fake for pid, (_, fake) in pairs.items()},
        **kw,
    )


@pytest.fixture
def sample(tmp_path):
    work = tmp_path / "in"
    work.mkdir()
    for name in ("acme_vpn.json", "acme_vpn.manifest.json"):
        shutil.copy(FIXTURES / name, work / name)
    return work / "acme_vpn.json"


@pytest.fixture
def pkgs(tmp_path):
    d = tmp_path / "packages"
    d.mkdir(mode=0o755)
    return d


# --- acceptance: two kinds, probe, then the fixture end to end -------------------------------


def test_two_kinds_pass_the_probe_and_run_the_fixture(sample, pkgs, tmp_path, manifest):
    anth, oai = two_kinds(price_in_per_mtok=3.0, price_out_per_mtok=15.0)
    probes = {
        "acme-anth": probe(anth, never, FakeAnthropic([OK])),
        "acme-oai": probe(oai, never, FakeOpenAI([OK])),
    }
    assert all(r.ok and r.mode == "json_schema" for r in probes.values())
    anth = anth.model_copy(update={"probe": probes["acme-anth"]})
    oai = oai.model_copy(update={"probe": probes["acme-oai"]})

    fa, fo = FakeAnthropic([PROFILE]), FakeOpenAI([proposal()])
    llm = routed(
        tmp_path,
        {"acme-anth": (anth, fa), "acme-oai": (oai, fo)},
        {"profiler": ("acme-anth", None), "index_time": ("acme-oai", None)},
    )
    calls = []
    llm.on_call = calls.append
    splunk = FakeSplunk([vpn_events(manifest)])
    result = run(sample, llm, splunk, "pmx_test", pkgs, out=lambda *_: None, stages=("index-time",))
    assert result.status == "passed" and result.attempts == 1
    assert len(fa.requests) == len(fo.requests) == 1
    assert "Profiler" in fa.requests[0]["system"]  # anthropic shape: system outside messages
    assert fo.requests[0]["messages"][0]["role"] == "system"
    assert [(c.agent, c.provider, c.model, c.outcome) for c in calls] == [
        ("profiler", "acme-anth", "model-acme-anth", "ok"),
        ("index_time", "acme-oai", "model-acme-oai", "ok"),
    ]
    # cost per call from each provider's prices: anthropic fake 40 in / 60 out, openai 50 / 50
    assert calls[0].usage.cost_usd == pytest.approx((40 * 3 + 60 * 15) / 1e6)
    assert calls[1].usage.cost_usd == pytest.approx((50 * 3 + 50 * 15) / 1e6)
    assert llm.cost == pytest.approx(sum(c.usage.cost_usd for c in calls))


# --- fallback: infra only, never for bad output ---------------------------------------------


@pytest.mark.parametrize("bad", [completion("not json"), completion('{"format": 1}')])
def test_bad_output_across_kinds_never_reaches_the_fallback(tmp_path, bad):
    """Unparseable and schema-invalid replies alike: retried on the primary, never elsewhere."""
    anth, oai = two_kinds()
    fo, fa = FakeOpenAI([bad] * 3), FakeAnthropic([PROFILE])
    llm = routed(
        tmp_path,
        {"acme-oai": (oai, fo), "acme-anth": (anth, fa)},
        {"profiler": ("acme-oai", "acme-anth")},
    )
    calls = []
    llm.on_call = calls.append
    with pytest.raises(BadOutput):
        llm.structured("s", "u", LogProfile, agent="profiler")
    assert len(fo.requests) == 3 and fa.requests == []
    assert [c.outcome for c in calls] == ["bad_output"] * 3


def test_a_fallback_reply_that_is_bad_output_stays_within_the_retry_cap(tmp_path):
    """Primary down, fallback answers badly: the bad output is retried at most twice more in
    total (each retry goes primary first), never an unbounded loop across providers."""
    anth, oai = two_kinds()
    down = [openai.APIConnectionError(request=REQ)] * 3
    fo, fa = FakeOpenAI(down), FakeAnthropic([{"nope": 1}] * 3)
    llm = routed(
        tmp_path,
        {"acme-oai": (oai, fo), "acme-anth": (anth, fa)},
        {"profiler": ("acme-oai", "acme-anth")},
    )
    with pytest.raises(BadOutput):
        llm.structured("s", "u", LogProfile, agent="profiler")
    assert len(fo.requests) == 3 and len(fa.requests) == 3


def test_infra_on_one_kind_falls_back_to_the_other_and_both_calls_are_recorded(tmp_path):
    anth, oai = two_kinds(price_in_per_mtok=1.0, price_out_per_mtok=1.0)
    fa = FakeAnthropic([status_error(anthropic.InternalServerError, 529)])
    fo = FakeOpenAI([PROFILE])
    llm = routed(
        tmp_path,
        {"acme-anth": (anth, fa), "acme-oai": (oai, fo)},
        {"profiler": ("acme-anth", "acme-oai")},
    )
    calls = []
    llm.on_call = calls.append
    assert llm.structured("s", "u", LogProfile, agent="profiler").sourcetype == "acme:vpn"
    assert [(c.provider, c.outcome) for c in calls] == [
        ("acme-anth", "infra_error"),
        ("acme-oai", "ok"),
    ]
    assert calls[1].usage.cost_usd == pytest.approx(100 / 1e6)


# --- per-run cost cap across two providers (LLM10) ------------------------------------------


def test_the_run_cost_cap_counts_every_provider(tmp_path):
    """Cost on one provider counts against the cap before a call to another (LLM10)."""
    anth, oai = two_kinds(price_in_per_mtok=1000.0, price_out_per_mtok=1000.0)
    fa, fo = FakeAnthropic([PROFILE]), FakeOpenAI([proposal()])
    llm = routed(
        tmp_path,
        {"acme-anth": (anth, fa), "acme-oai": (oai, fo)},
        {"profiler": ("acme-anth", None), "index_time": ("acme-oai", None)},
        cost_ceiling_usd=0.05,
    )
    llm.structured("s", "u", LogProfile, agent="profiler")  # 100 tokens: 0.1 USD
    assert llm.cost == pytest.approx(0.1)
    with pytest.raises(CostCeilingExceeded):
        llm.structured("s", "u", LogProfile, agent="index_time")
    assert fo.requests == []


def test_the_cost_cap_also_stops_the_fallback(tmp_path):
    """A primary's billed bad output spends the cap: the infra fallback of a later call is not
    reached either."""
    anth, oai = two_kinds(price_in_per_mtok=1000.0, price_out_per_mtok=1000.0)
    fo = FakeOpenAI([completion("bad", tokens=100)])
    fa = FakeAnthropic([PROFILE])
    llm = routed(
        tmp_path,
        {"acme-oai": (oai, fo), "acme-anth": (anth, fa)},
        {"profiler": ("acme-oai", "acme-anth")},
        cost_ceiling_usd=0.05,
    )
    with pytest.raises(CostCeilingExceeded):
        llm.structured("s", "u", LogProfile, agent="profiler")
    assert len(fo.requests) == 1 and fa.requests == []


# --- the key in an SDK error body -----------------------------------------------------------


def _echo(cls, code):
    return cls(
        f"Incorrect API key provided: {KEY}",
        response=httpx.Response(code, request=REQ, text=f'{{"key": "{KEY}"}}'),
        body={"error": {"message": f"bad key {KEY}"}},
    )


@pytest.mark.parametrize(
    ("kind", "error", "raised"),
    [
        ("anthropic", _echo(anthropic.AuthenticationError, 401), ProviderError),
        ("anthropic", _echo(anthropic.InternalServerError, 500), InfraError),
        ("openai_compatible", _echo(openai.InternalServerError, 500), InfraError),
        ("openai_compatible", _echo(openai.PermissionDeniedError, 403), ProviderError),
    ],
)
def test_a_key_echoed_by_the_provider_never_surfaces(tmp_path, caplog, kind, error, raised):
    p = provider("acme-x", kind=kind)
    fake = (FakeAnthropic if kind == "anthropic" else FakeOpenAI)([error])
    llm = routed(tmp_path, {"acme-x": (p, fake)}, {"profiler": ("acme-x", None)})
    calls = []
    llm.on_call = calls.append
    with caplog.at_level(logging.DEBUG), pytest.raises(raised) as e:
        llm.structured("s", "u", LogProfile, agent="profiler")
    texts = [str(e.value), repr(e.value), caplog.text, *(c.model_dump_json() for c in calls)]
    assert all(KEY not in t for t in texts)
    assert e.value.__cause__ is None and e.value.__suppress_context__
