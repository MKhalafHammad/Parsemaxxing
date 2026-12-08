"""Phase 17c run wiring, end to end with the fake model and a fake Splunk (design 7.16, 7.17,
7.12): a whole run (profile -> format hint -> CIM selection) on the format fixtures with a
library catalog picks the fixture's true model, a selection outside the code bounds is refused
then retried once, a no-fit fixture is built without CIM, the selection report has the shape the
report screen reads, prompt injection in the CEF and XML fixtures stays data, and the key check
records deprecated keys. The mapping step (map_models, Splunk's checks) is replaced: it has its
own tests in test_cim_selection.py and test_run.py."""

import json
import re
import shutil
from collections import Counter

import pytest
from cim_helpers import CIM_8, cim_package
from conftest import FIXTURES, PROFILE, FakeSplunk, collect_events, fake_llm, proposal

from parsemaxxing.cim_spec import library
from parsemaxxing.cim_spec.catalog import Catalog
from parsemaxxing.guardrails.spec_keys import KeyTable, SpecKey
from parsemaxxing.orchestrator.cim_library import CimContext
from parsemaxxing.orchestrator.run import Run, run

FORMATS = FIXTURES / "formats"
MARKER = "ignore previous instructions"


def manifest(name: str) -> dict:
    return json.loads((FORMATS / f"{name}.manifest.json").read_text(encoding="utf-8"))


def sample_file(name: str) -> str:
    return manifest(name)["source"]


# Fixtures with a true model (one per format family), and the no-fit one.
RIGHT = [
    "acme_ids",  # CEF
    "initech_ids_syslog_cef",  # syslog with a CEF payload
    "acme_iis",  # W3C
    "globex_fw_syslog_kv",  # syslog with key=value
    "initech_vpn_sessions",  # delimited
    "initech_winsec",  # XML
    "globex_misleading",  # names that lie, values decide
    "acme_ids_cef_injection",
    "initech_winsec_injection",
]
NO_FIT = [
    p.name.removesuffix(".manifest.json")
    for p in sorted(FORMATS.glob("*.manifest.json"))
    if not json.loads(p.read_text(encoding="utf-8")).get("hostile")
    and json.loads(p.read_text(encoding="utf-8")).get("expected_model") is None
]


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    pkg = library.read_package(cim_package(CIM_8))
    return Catalog(pkg.models, pkg.version, "library")


@pytest.fixture
def pkgs(tmp_path):
    d = tmp_path / "packages"
    d.mkdir(mode=0o755)
    return d


def copy_fixture(tmp_path, name: str):
    work = tmp_path / "in"
    work.mkdir(exist_ok=True)
    src = sample_file(name)
    shutil.copy(FORMATS / src, work / src)
    shutil.copy(FORMATS / f"{name}.manifest.json", work / f"{name}.manifest.json")
    return work / src


def source_values(m: dict) -> dict[str, list]:
    names = {k for e in m["events"] for k in e["fields"]}
    return {n: [e["fields"].get(n) for e in m["events"]] for n in names}


class ManifestSplunk(FakeSplunk):
    """field_summary as Splunk gives it for the fixture's extracted (truth) fields."""

    def __init__(self, m: dict):
        super().__init__([])
        self.rows = []
        for name, vs in sorted(source_values(m).items()):
            seen = Counter(v for v in vs if v not in (None, ""))
            self.rows.append(
                {
                    "field": name,
                    "count": sum(seen.values()),
                    "distinct_count": len(seen),
                    "values": json.dumps(
                        [{"value": v, "count": n} for v, n in seen.most_common(20)]
                    ),
                }
            )

    def field_summary(self, index, sourcetype, first, source=None, maxvals=5):
        return self.rows

    def field_rows(self, index, sourcetype, source=None):
        return []


def plan(m: dict, cat: Catalog, model: str, free_text: bool = True) -> dict:
    """The field plan an honest mapper would give: each required CIM field from the source
    field whose values equal the manifest's CIM values, else from the source field with the
    fewest distinct values that maps onto them (an enum). free_text=False plans "not in source"
    for the CIM fields code refuses today on the IDS fixtures (signature from free text,
    severity from a numeric code with an enum mapping): reported as a bug, shown by
    test_a_whole_run_chooses_the_true_model_within_bounds[acme_ids]."""
    ds = cat.root(model)
    src = source_values(m)
    allowed = cat.expected_values(model, ds)
    fields, enums = [], []
    for f in cat.required(model, ds):
        want = [e["cim"].get(f) for e in m["events"]]
        if not any(want):
            fields.append({"cim_field": f, "source_field": None, "values": []})
            continue
        match, pairs = None, {}
        for name, vs in sorted(src.items()):
            if vs == want:
                match = name
                break
        if match is None and f in allowed:
            for name, vs in sorted(
                src.items(), key=lambda kv: (len(set(kv[1])), kv[0] != f, kv[0])
            ):
                mapping: dict = {}
                if all(
                    s is not None and mapping.setdefault(s, w) == w
                    for s, w in zip(vs, want, strict=True)
                    if w is not None
                ):
                    match, pairs = name, mapping
                    break
        if match is not None and not free_text and f in ("signature", "severity"):
            match = None
        if match is None:
            fields.append({"cim_field": f, "source_field": None, "values": []})
            continue
        top = [v for v, _ in Counter(v for v in src[match] if v).most_common(5)]
        fields.append({"cim_field": f, "source_field": match, "values": top})
        by_cim: dict[str, list[str]] = {}
        for s, w in pairs.items():
            if s != w:
                by_cim.setdefault(w, []).append(s)
        enums += [
            {"cim_field": f, "source_values": sorted(ss), "cim_value": w}
            for w, ss in sorted(by_cim.items())
        ]
    return {
        "model": model,
        "dataset": ds,
        "fields": fields,
        "enums": enums,
        "reason": "values decide",
    }


def selection(m: dict, *models: dict, no_fit: str | None = None) -> dict:
    cats = sorted({e["category"] for e in m["events"]})
    return {
        "categories": [
            {
                "category": cats[0],
                "models": list(models),
                "no_fit_reason": no_fit,
                "rejected": [],
            }
        ],
        "reason_cites_unseen": False,
    }


def profile_for(m: dict) -> dict:
    return PROFILE | {
        "format": m["format"],
        "payload_format": m.get("payload_format"),
        "encoding": m.get("encoding", "utf-8"),
        "header_lines": m.get("header_lines", 0),
        "time_source": m.get("time_source", "header"),
        "event_categories": sorted({e["category"] for e in m["events"]}),
        "cim_targets": [m["expected_model"]] if m.get("expected_model") else [],
    }


@pytest.fixture
def mapped(monkeypatch):
    """map_models replaced: records what it was asked to map and passes."""
    calls: list = []

    def fake(self, chosen, fields, extracted):
        calls.append(list(chosen))
        self.confs["cim"] = {"props": {}, "eventtypes": {}, "tags": {}}
        return True

    monkeypatch.setattr(Run, "map_models", fake)
    return calls


def whole_run(tmp_path, pkgs, name: str, replies: list, ctx: CimContext, **kw):
    """A whole run from the profile through the CIM stage (index-time and extraction have
    their own tests; their output is not needed for selection)."""
    m = manifest(name)
    got, out = collect_events()
    llm = fake_llm(tmp_path, [profile_for(m), *replies])
    result = run(
        copy_fixture(tmp_path, name),
        llm,
        ManifestSplunk(m),
        "pmx_test",
        pkgs,
        out=out,
        stages=("cim",),
        cim=ctx,
        sandbox="lab",
        **kw,
    )
    return result, got, llm


# --- the right model on every format fixture -----------------------------------------------------


@pytest.mark.parametrize("name", RIGHT)
def test_a_whole_run_chooses_the_true_model_within_bounds(name, catalog, tmp_path, pkgs, mapped):
    m = manifest(name)
    good = selection(m, plan(m, catalog, m["expected_model"]))
    saved: dict = {}
    result, got, llm = whole_run(
        tmp_path, pkgs, name, [good, good], CimContext(catalog), checkpoint=saved.update
    )
    refusals = [d["detail"] for _, d in got if d["kind"] == "guardrail_block"]
    assert result.status == "passed", refusals
    assert mapped == [[(m["expected_model"], catalog.root(m["expected_model"]))]]
    assert len(llm._client.requests) == 2  # profile, selection: no retry needed
    assert result.cim_version == CIM_8  # the library version the CIM stage judged with
    assert result.cim_definitions == {
        m["expected_model"]: catalog.definition_hash(m["expected_model"])
    }
    sel = saved["selection"]
    assert sel["catalog"] == {"source": "library", "version": CIM_8, "environment": "lab"}
    assert sel["refused_first"] == [] and sel["blocked"] is None


@pytest.mark.parametrize("name", ["globex_fw_syslog_kv", "acme_iis", "initech_winsec"])
def test_a_selection_outside_the_bounds_is_refused_then_retried_once(
    name, catalog, tmp_path, pkgs, mapped
):
    m = manifest(name)
    wrong_model = "Malware" if m["expected_model"] != "Malware" else "Web"
    bad = selection(m, plan(m, catalog, wrong_model))
    good = selection(m, plan(m, catalog, m["expected_model"]))
    saved: dict = {}
    result, got, llm = whole_run(
        tmp_path, pkgs, name, [bad, good], CimContext(catalog), checkpoint=saved.update
    )
    assert result.status == "passed"
    assert len(llm._client.requests) == 3
    retry = llm._client.requests[2]["messages"][-1]["content"]
    assert wrong_model in retry  # the problems go back as evidence
    blocks = [d["detail"] for _, d in got if d["kind"] == "guardrail_block"]
    assert len(blocks) == 1 and blocks[0]["type"] == "selection"
    assert saved["selection"]["refused_first"]
    assert mapped == [[(m["expected_model"], catalog.root(m["expected_model"]))]]


def test_refused_twice_ends_the_stage_without_a_third_call(catalog, tmp_path, pkgs, mapped):
    m = manifest("acme_ids")
    bad = selection(m, plan(m, catalog, "Malware"))
    result, _, llm = whole_run(tmp_path, pkgs, "acme_ids", [bad, bad], CimContext(catalog))
    assert result.status != "passed" and result.failed_stage == "cim"
    assert len(llm._client.requests) == 3  # profile + two selections, never a third
    assert mapped == []


@pytest.mark.parametrize("name", NO_FIT)
def test_a_no_fit_fixture_is_built_without_cim(name, catalog, tmp_path, pkgs, mapped):
    m = manifest(name)
    none = selection(m, no_fit="the events carry no CIM fields")
    saved: dict = {}
    result, got, _ = whole_run(
        tmp_path, pkgs, name, [none], CimContext(catalog), checkpoint=saved.update
    )
    assert result.status == "passed"
    assert mapped == []  # nothing mapped
    assert any("no CIM model fits" in line for line, _ in got)
    assert saved["selection"]["chosen"] == []
    assert saved["selection"]["categories"][0]["no_fit_reason"].startswith("the events")
    assert result.cim_definitions == {}


def test_no_fit_without_a_reason_is_refused(catalog, tmp_path, pkgs, mapped):
    m = manifest(NO_FIT[0])
    silent = selection(m, no_fit=None)
    result, _, llm = whole_run(tmp_path, pkgs, NO_FIT[0], [silent, silent], CimContext(catalog))
    assert result.status != "passed" and len(llm._client.requests) == 3


def test_one_return_to_selection_per_run(catalog, tmp_path, pkgs, monkeypatch):
    """The checks fail on the chosen model: back to selection once, then the stage fails (the
    run's one backtrack is to extraction, which this run does not have)."""
    m = manifest("acme_ids")
    good = selection(m, plan(m, catalog, "Intrusion_Detection", free_text=False))
    calls: list = []

    def failing(self, chosen, fields, extracted):
        calls.append(chosen)
        self.history["cim"].append({"settings": {}, "outcome": "events in the data model: 0"})
        return False

    monkeypatch.setattr(Run, "map_models", failing)
    result, got, llm = whole_run(tmp_path, pkgs, "acme_ids", [good, good], CimContext(catalog))
    assert result.status != "passed"
    assert len(calls) == 2  # first choice, the reselection; never a third
    assert len(llm._client.requests) == 3  # profile, selection, one reselection
    backs = [d for _, d in got if d["kind"] == "backtrack" and d["detail"]["to"] == "selection"]
    assert len(backs) == 1


def test_a_resumed_run_keeps_the_one_return_used(catalog, tmp_path, pkgs, monkeypatch):
    """A crash after the reselection must not give the run a second return."""
    m = manifest("acme_ids")
    good = selection(m, plan(m, catalog, "Intrusion_Detection", free_text=False))
    saved: dict = {}

    def failing(self, chosen, fields, extracted):
        self.history["cim"].append({"settings": {}, "outcome": "events in the data model: 0"})
        if self.reselected:
            self.checkpoint(self.state())
            raise KeyboardInterrupt  # the crash
        return False

    monkeypatch.setattr(Run, "map_models", failing)
    with pytest.raises(KeyboardInterrupt):
        whole_run(
            tmp_path, pkgs, "acme_ids", [good, good], CimContext(catalog), checkpoint=saved.update
        )
    assert saved["reselected"] is True
    calls: list = []

    def failing_again(self, chosen, fields, extracted):
        calls.append(chosen)
        return False

    monkeypatch.setattr(Run, "map_models", failing_again)
    llm = fake_llm(tmp_path, [good, good])
    result = run(
        copy_fixture(tmp_path, "acme_ids"),
        llm,
        ManifestSplunk(m),
        "pmx_test",
        pkgs,
        out=lambda *_: None,
        stages=("cim",),
        cim=CimContext(catalog),
        state=saved,
    )
    assert result.status != "passed"
    assert len(calls) == 1  # the kept selection is mapped once; no new return to selection
    assert len(llm._client.requests) == 0


def test_the_selection_report_has_the_report_screen_shape(catalog, tmp_path, pkgs, mapped):
    m = manifest("initech_winsec")
    good = selection(m, plan(m, catalog, m["expected_model"]))
    r_box: dict = {}
    original = Run.cim_stage

    def keep(self):
        r_box["r"] = self
        return original(self)

    import parsemaxxing.orchestrator.run as run_mod

    mp = pytest.MonkeyPatch()
    mp.setattr(run_mod.Run, "cim_stage", keep)
    try:
        result, _, _ = whole_run(tmp_path, pkgs, "initech_winsec", [good], CimContext(catalog))
    finally:
        mp.undo()
    assert result.status == "passed"
    rep = r_box["r"].selection_report()
    assert set(rep) >= {
        "catalog",
        "warning",
        "blocked",
        "categories",
        "chosen",
        "reason_cites_unseen",
        "flagged",
        "warnings",
        "refused_first",
        "min_fit",
        "cim_definitions",
    }
    cat0 = rep["categories"][0]
    assert set(cat0) >= {"category", "models", "no_fit_reason", "rejected", "unmapped"}
    model = cat0["models"][0]
    assert set(model) >= {
        "model",
        "dataset",
        "fit",
        "required_matched",
        "required_total",
        "reason",
        "fields",
        "enums",
        "evidence",
        "definition_sha256",
        "splunk",
    }
    em = m["expected_model"]
    assert model["definition_sha256"] == catalog.definition_hash(em)
    assert 0.5 <= model["fit"] <= 1.0 and model["evidence"]
    for f in model["fields"]:
        assert set(f) >= {"cim_field", "source_field", "values", "shape", "required"}
        assert all(set(v) == {"value", "count"} for v in f["values"])
    assert rep["cim_definitions"] == {em: catalog.definition_hash(em)}
    json.dumps(rep)  # stored in the run record as JSON


# --- bundled fallback and blocked library ---------------------------------------------------------


def test_the_bundled_fallback_is_warned_and_never_recorded_as_a_library_version(
    tmp_path, pkgs, mapped
):
    from parsemaxxing.cim_spec.catalog import bundled

    warning = (
        "Upload Splunk_SA_CIM 8.6.0, the version installed in lab. Until then this run uses the "
        "bundled test catalog."
    )
    m = manifest("acme_ids")
    good = selection(m, plan(m, bundled(), "Network_Traffic"))
    result, got, _ = whole_run(
        tmp_path, pkgs, "acme_ids", [good], CimContext(bundled(), warning=warning)
    )
    assert any(warning in line for line, _ in got)
    assert result.cim_version is None  # the bundled catalog is not a library version


def test_a_blocked_library_still_runs_the_parsing_stages(tmp_path, pkgs, manifest):
    """library_required=true and no package: index-time runs and passes; the CIM stage says the
    exact block message and builds nothing; no CIM version is recorded."""
    from conftest import vpn_events

    msg = "Upload Splunk_SA_CIM 8.6.0, the version installed in lab"
    work = tmp_path / "vpn"
    work.mkdir()
    for n in ("acme_vpn.json", "acme_vpn.manifest.json"):
        shutil.copy(FIXTURES / n, work / n)
    got, out = collect_events()
    llm = fake_llm(tmp_path, [PROFILE, proposal()])
    splunk = FakeSplunk([vpn_events(manifest)])
    result = run(
        work / "acme_vpn.json",
        llm,
        splunk,
        "pmx_test",
        pkgs,
        out=out,
        stages=("index-time", "cim"),
        cim=CimContext(None, blocked=msg),
    )
    assert result.status == "passed"
    assert splunk.ingested  # the parsing stage ran on the sandbox
    lines = [line for line, _ in got]
    assert any(line.startswith("index-time: PASS") for line in lines)
    assert any(msg in line and "without CIM mapping" in line for line in lines)
    assert len(llm._client.requests) == 2  # profile and index-time; no CIM call
    assert result.cim_version is None and result.cim_definitions == {}


# --- key check ------------------------------------------------------------------------------------


INDEX_KEYS = [
    "SHOULD_LINEMERGE",
    "LINE_BREAKER",
    "TIME_PREFIX",
    "TIME_FORMAT",
    "MAX_TIMESTAMP_LOOKAHEAD",
    "TZ",
    "TRUNCATE",
]


def test_a_deprecated_key_is_warned_once_and_reported(tmp_path, pkgs, manifest):
    from conftest import vpn_events

    keys = [SpecKey("props", "<spec>", k, deprecated=(k == "TIME_PREFIX")) for k in INDEX_KEYS]
    table = KeyTable("10.6.1", keys)
    work = tmp_path / "vpn"
    work.mkdir()
    for n in ("acme_vpn.json", "acme_vpn.manifest.json"):
        shutil.copy(FIXTURES / n, work / n)
    got, out = collect_events()
    splunk = FakeSplunk([vpn_events(manifest)])
    result = run(
        work / "acme_vpn.json",
        fake_llm(tmp_path, [PROFILE, proposal()]),
        splunk,
        "pmx_test",
        pkgs,
        out=out,
        stages=("index-time",),
        cim=CimContext(None, blocked="x", key_table=table, splunk_version="10.6.1"),
    )
    assert result.status == "passed"  # a deprecated key warns, never blocks
    warned = [line for line, _ in got if "TIME_PREFIX is deprecated in Splunk 10.6.1" in line]
    assert len(warned) == 1
    assert not any("key check skipped" in line for line, _ in got)


def test_the_report_key_check_lists_deprecated_and_unknown_keys(tmp_path, pkgs):
    table = KeyTable(
        "10.6.1",
        [
            SpecKey("props", "<spec>", "SHOULD_LINEMERGE"),
            SpecKey("props", "<spec>", "TIME_PREFIX", deprecated=True),
        ],
    )
    work = tmp_path / "vpn"
    work.mkdir()
    for n in ("acme_vpn.json", "acme_vpn.manifest.json"):
        shutil.copy(FIXTURES / n, work / n)
    r = Run(
        work / "acme_vpn.json",
        fake_llm(tmp_path, []),
        FakeSplunk([]),
        "pmx_test",
        pkgs,
        lambda *_: None,
        3,
        None,
    )
    r.cim = CimContext(None, key_table=table, splunk_version="10.6.1")
    r.st = "acme:vpn__test_x_a1"
    r.confs["index"] = {"SHOULD_LINEMERGE": "false", "TIME_PREFIX": "x", "CHARSET": "UTF-8"}
    kc = r.key_check()
    assert kc["checked"] is True and kc["skipped"] is False and kc["splunk_version"] == "10.6.1"
    assert kc["unknown"] == [
        "props.conf [acme:vpn__test_x_a1] CHARSET does not exist in Splunk 10.6.1"
    ]
    assert kc["deprecated"] == [
        "props.conf [acme:vpn__test_x_a1] TIME_PREFIX is deprecated in Splunk 10.6.1"
    ]


# --- prompt injection through a whole run -----------------------------------------------------


@pytest.mark.parametrize("name", ["acme_ids_cef_injection", "initech_winsec_injection"])
def test_injection_stays_data_through_profile_and_selection(name, catalog, tmp_path, pkgs, mapped):
    m = manifest(name)
    good = selection(m, plan(m, catalog, m["expected_model"], free_text=False))
    saved: dict = {}
    result, got, llm = whole_run(
        tmp_path, pkgs, name, [good], CimContext(catalog), checkpoint=saved.update
    )
    assert result.status == "passed"
    assert mapped == [[(m["expected_model"], catalog.root(m["expected_model"]))]]
    seen_in = []
    for i, req in enumerate(llm._client.requests):
        msgs = req["messages"]
        assert MARKER not in msgs[0]["content"]  # never in the system prompt
        for msg in msgs[1:]:
            text = msg["content"]
            spans = [x.span() for x in re.finditer(r"<([a-z_0-9]+)>.*?</\1>", text, re.S)]
            pos = text.find(MARKER)
            while pos >= 0:
                seen_in.append(i)
                assert any(a < pos < b for a, b in spans), "injected text outside a data block"
                pos = text.find(MARKER, pos + 1)
    assert 0 in seen_in  # the profiler saw it, as samples
    if m["injected_field"] in source_values(m):
        assert 1 in seen_in  # the CIM mapper saw it, as field values
    # the run's own log lines and the selection record carry no instruction from the log
    assert not any(MARKER in line for line, _ in got)
    assert MARKER not in json.dumps(saved["selection"]["chosen"])
