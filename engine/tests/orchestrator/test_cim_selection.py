"""The CIM stage's data model selection (design 7.16) and the run's format and key checks (7.17,
7.12), with the fake model: code scores, the mapper selects, code bounds it with one retry,
"no CIM model fits" builds without CIM, a poor choice goes back to selection once, a blocked
library builds a parsing-only add-on, the spec key table blocks unknown keys and a skipped check
is said, and the format hint reaches the Profiler."""

import json
import shutil
from types import SimpleNamespace

import pytest
from conftest import FIXTURES, PROFILE, FakeSplunk, collect_events, fake_llm

from parsemaxxing.cim_spec.catalog import bundled
from parsemaxxing.guardrails.spec_keys import KeyTable, SpecKey
from parsemaxxing.orchestrator.caps import IngestCaps
from parsemaxxing.orchestrator.cim_library import CimContext
from parsemaxxing.orchestrator.run import Run, run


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


def summary_row(name: str, values: list[tuple[str, int]], count: int = 60) -> dict:
    return {
        "field": name,
        "count": count,
        "distinct_count": len(values),
        "values": json.dumps([{"value": v, "count": n} for v, n in values]),
    }


class SelectSplunk(FakeSplunk):
    def __init__(self):
        super().__init__([])
        self.summary = [
            summary_row("user", [("alice", 30), ("bob", 30)]),
            summary_row("result", [("success", 40), ("failure", 15), ("locked", 5)]),
            summary_row("src_ip", [("192.0.2.10", 30), ("198.51.100.7", 30)]),
        ]

    def field_summary(self, index, sourcetype, first, source=None, maxvals=5):
        return self.summary

    def field_rows(self, index, sourcetype, source=None):
        return []


def make_run(sample, pkgs, tmp_path, replies, ctx: CimContext | None = None):
    got, out = collect_events()
    r = Run(
        sample,
        fake_llm(tmp_path, replies),
        SelectSplunk(),
        "pmx_test",
        pkgs,
        out,
        3,
        IngestCaps(None, job_mb=20, daily_mb=500),
    )
    from parsemaxxing.agents.profiler import LogProfile

    r.prof = LogProfile.model_validate(PROFILE)
    r.st = "acme:vpn__test_x_a1"
    if ctx is not None:
        r.cim = ctx
    return r, got


def plan(model: str = "Authentication", **mapped) -> dict:
    cat = bundled()
    if model not in cat.models():
        return {"model": model, "dataset": model, "fields": [], "enums": [], "reason": "x"}
    fields = []
    for f in cat.required(model):
        src = mapped.get(f)
        fields.append(
            {
                "cim_field": f,
                "source_field": src[0] if src else None,
                "values": src[1] if src else [],
            }
        )
    return {
        "model": model,
        "dataset": cat.root(model),
        "fields": fields,
        "enums": [],
        "reason": "users sign in <script>alert(1)</script>",
    }


def selection(*models: dict, no_fit: str | None = None, unseen: bool = False) -> dict:
    return {
        "categories": [
            {
                "category": "auth",
                "models": list(models),
                "no_fit_reason": no_fit,
                "rejected": [{"model": "Web", "reason": "no URL-shaped field"}],
            }
        ],
        "reason_cites_unseen": unseen,
    }


LOOSE = CimContext(bundled(), min_fit=0.0)


def test_a_selection_within_bounds_is_recorded_for_the_report(sample, pkgs, tmp_path):
    good = selection(plan(user=("user", ["alice", "bob"])))
    r, got = make_run(sample, pkgs, tmp_path, [good], LOOSE)
    assert r.select_models() == [("Authentication", "Authentication")]
    rec = r.selection
    cat = rec["categories"][0]
    m = cat["models"][0]
    assert m["reason"].startswith("users sign in <script>")  # kept as data
    user = next(f for f in m["fields"] if f["cim_field"] == "user")
    assert user["source_field"] == "user" and user["values"][0] == {"value": "alice", "count": 30}
    assert cat["rejected"][0]["model"] == "Web" and cat["rejected"][0]["fit"] is not None
    assert rec["catalog"]["source"] == "bundled" and rec["chosen"] == [
        ["Authentication", "Authentication"]
    ]
    assert m["definition_sha256"] == bundled().definition_hash("Authentication")
    assert any(e[1]["kind"] == "proposal" and "selection" in e[0] for e in got)
    # resumed from the checkpoint: no second model call
    assert r.select_models() == [("Authentication", "Authentication")]


def test_a_refused_selection_is_retried_once_with_the_problems(sample, pkgs, tmp_path):
    bad = selection(plan("Not_A_Model"))
    good = selection(plan())
    r, got = make_run(sample, pkgs, tmp_path, [bad, good], LOOSE)
    assert r.select_models() == [("Authentication", "Authentication")]
    second = r.llm._client.requests[1]["messages"][-1]["content"]
    assert "Not_A_Model" in second and "not a data model" in second
    assert r.selection["refused_first"]
    assert any(e[1]["kind"] == "guardrail_block" for e in got)


def test_refused_twice_fails_the_stage_with_evidence(sample, pkgs, tmp_path):
    bad = selection(plan("Not_A_Model"))
    r, _ = make_run(sample, pkgs, tmp_path, [bad, bad], LOOSE)
    assert r.select_models() is None
    assert "selection refused" in r.history["cim"][-1]["outcome"]


def test_a_fit_below_the_minimum_is_refused_unless_unseen_fields_are_cited(sample, pkgs, tmp_path):
    strict = CimContext(bundled(), min_fit=0.99)
    r, _ = make_run(sample, pkgs, tmp_path, [selection(plan()), selection(plan())], strict)
    assert r.select_models() is None
    r, _ = make_run(sample, pkgs, tmp_path, [selection(plan(), unseen=True)], strict)
    assert r.select_models() == [("Authentication", "Authentication")]
    assert r.selection["flagged"] and r.selection["reason_cites_unseen"]


def test_no_cim_model_fits_builds_without_cim(sample, pkgs, tmp_path):
    none = selection(no_fit="heartbeat events carry no CIM fields")
    r, got = make_run(sample, pkgs, tmp_path, [none], LOOSE)
    assert r.cim_stage() is True
    assert r.confs["cim"] == {}
    assert r.selection["categories"][0]["no_fit_reason"].startswith("heartbeat")
    assert any("no CIM model fits" in line for line, _ in got)


def test_a_poor_choice_goes_back_to_selection_once(sample, pkgs, tmp_path, monkeypatch):
    r, got = make_run(sample, pkgs, tmp_path, [selection(plan()), selection(plan())], LOOSE)
    calls = []

    def fail(chosen, fields, extracted):
        calls.append(chosen)
        r.history["cim"].append({"settings": {}, "outcome": "events in the data model: 0"})
        return False

    monkeypatch.setattr(r, "map_models", fail)
    monkeypatch.setattr(r, "field_values", lambda source=None: "user (count 60, distinct 2)")
    assert r.cim_stage() is False
    assert len(calls) == 2 and r.reselected
    assert len(r.llm._client.requests) == 2  # one selection, one reselection, never a third
    third = r.llm._client.requests[1]["messages"][-1]["content"]
    assert "events in the data model: 0" in third
    assert r.selection["reselected"]["evidence"].startswith("events in the data model")
    assert any(e[1]["kind"] == "backtrack" for e in got)


def test_a_blocked_library_builds_a_parsing_only_add_on(sample, pkgs, tmp_path):
    msg = "Upload Splunk_SA_CIM 8.6.0, the version installed in lab"
    r, got = make_run(sample, pkgs, tmp_path, [], CimContext(None, blocked=msg))
    assert r.cim_stage() is True
    assert r.confs["cim"] == {} and r.selection["blocked"] == msg
    assert r.llm._client.requests == []
    assert any(msg in line for line, _ in got)
    assert r.cim_definitions() == {}


def test_the_mapper_may_use_only_the_selected_models(sample, pkgs, tmp_path):
    from parsemaxxing.guardrails.index_time import GuardrailBlock

    p = SimpleNamespace(eventtypes=[SimpleNamespace(model="Web")])
    with pytest.raises(GuardrailBlock, match="not selected"):
        Run.only_chosen(p, ["Authentication"], {})


def test_an_unknown_key_for_the_sandbox_version_is_blocked(sample, pkgs, tmp_path):
    table = KeyTable("10.6.1", [SpecKey("props", "<spec>", "SHOULD_LINEMERGE")])
    r, _ = make_run(sample, pkgs, tmp_path, [], CimContext(bundled(), key_table=table))
    r.cim.splunk_version = "10.6.1"
    _, settings = r.propose(
        "index-time",
        lambda: SimpleNamespace(model_dump=lambda mode=None: {}),
        lambda p: {"SHOULD_LINEMERGE": "false", "CHARSET": "UTF-8"},
    )
    assert settings is None
    assert "CHARSET does not exist in Splunk 10.6.1" in r.history["index-time"][-1]["outcome"]
    _, settings = r.propose(
        "index-time",
        lambda: SimpleNamespace(model_dump=lambda mode=None: {}),
        lambda p: {"SHOULD_LINEMERGE": "x"},
    )
    assert settings == {"SHOULD_LINEMERGE": "x"}
    assert r.key_check()["checked"] is True


def test_a_skipped_key_check_is_said_and_reported(sample, pkgs, tmp_path):
    got, out = collect_events()
    run(
        sample,
        fake_llm(tmp_path, [PROFILE]),
        FakeSplunk([]),
        "pmx_test",
        pkgs,
        out=out,
        review=True,
        cim=CimContext(bundled()),
    )
    assert any(line.startswith("key check skipped: no spec bundle for Splunk") for line, _ in got)
    r, _ = make_run(sample, pkgs, tmp_path, [])
    assert r.key_check() == {
        "checked": False,
        "skipped": True,
        "splunk_version": None,
        "unknown": [],
        "deprecated": [],
    }


def test_the_format_hint_goes_to_the_profiler_and_is_checkpointed(sample, pkgs, tmp_path):
    saved = {}
    llm = fake_llm(tmp_path, [PROFILE | {"format": "kv"}])
    run(
        sample,
        llm,
        FakeSplunk([]),
        "pmx_test",
        pkgs,
        out=lambda *_: None,
        review=True,
        checkpoint=saved.update,
    )
    prompt = llm._client.requests[0]["messages"][-1]["content"]
    assert "<format_hint>" in prompt and '"format": "json"' in prompt
    assert saved["format_hint"]["format"] == "json"
    assert saved["format_disagreement"].startswith("format: detected json, profiler says kv")


def test_the_ledger_selection_event_carries_no_field_values(sample, pkgs, tmp_path):
    """P17c-L6: models, datasets and counts in the ledger; values only in the run record."""
    good = selection(plan(user=("user", ["alice", "bob"])))
    r, got = make_run(sample, pkgs, tmp_path, [good], LOOSE)
    r.select_models()
    (event,) = [m for line, m in got if m["kind"] == "proposal" and "selection" in line]
    text = json.dumps(event)
    assert "alice" not in text and "192.0.2.10" not in text and "<script>" not in text
    assert event["detail"]["selection"]["chosen"] == [["Authentication", "Authentication"]]
    assert "alice" in json.dumps(r.selection)  # kept for the report (purgeable record)


def test_a_format_disagreement_waits_for_a_human_even_when_auto_approved(sample, pkgs, tmp_path):
    """P17c-L3: auto-approve never skips the format pick; header_lines come from code."""
    saved = {}
    llm = fake_llm(tmp_path, [PROFILE | {"format": "kv", "header_lines": 3}])
    result = run(
        sample,
        llm,
        FakeSplunk([]),
        "pmx_test",
        pkgs,
        out=lambda *_: None,
        review=False,
        checkpoint=saved.update,
    )
    assert result.status == "profile_review"
    assert saved["profile"]["header_lines"] == 0  # the hint's, not the model's 3
    resumed = run(
        sample,
        fake_llm(tmp_path, []),
        FakeSplunk([]),
        "pmx_test",
        pkgs,
        out=lambda *_: None,
        review=False,
        state=dict(saved),
    )
    assert resumed.status == "profile_review"  # still no human pick
