"""Data model selection (design 7.16 steps 2 and 4): the fit score ranks the right model first
on every format fixture, values decide over misleading names, a no-fit fixture scores below the
minimum, and check_selection refuses a choice outside the code bounds."""

import json
from collections import Counter

import pytest
from cim_helpers import CIM_8, cim_package
from conftest import FIXTURES

fit = pytest.importorskip("parsemaxxing.cim_spec.fit")
library = pytest.importorskip("parsemaxxing.cim_spec.library")
cm = pytest.importorskip("parsemaxxing.agents.cim_mapper")
from parsemaxxing.cim_spec.catalog import Catalog  # noqa: E402

FORMATS = FIXTURES / "formats"
MANIFESTS = sorted(FORMATS.glob("*.manifest.json"))
MIN_FIT = 0.5  # the cim.min_fit default


def manifest(name: str) -> dict:
    return json.loads((FORMATS / f"{name}.manifest.json").read_text(encoding="utf-8"))


def selectable() -> list[str]:
    out = []
    for path in MANIFESTS:
        m = json.loads(path.read_text(encoding="utf-8"))
        if not m.get("hostile"):
            out.append(path.name.removesuffix(".manifest.json"))
    return out


def profiles(m: dict) -> list:
    """Value profiles as `fieldsummary` would give them for the extracted (truth) fields."""
    values: dict[str, list[str]] = {}
    for e in m["events"]:
        for k, v in e["fields"].items():
            values.setdefault(k, []).append(v)
    out = []
    for name, vs in values.items():
        seen = Counter(v for v in vs if v)
        out.append(
            fit.FieldProfile(
                name,
                sum(seen.values()) / m["event_count"],
                len(seen),
                seen.most_common(10),
                fit.value_shape(list(seen.elements()), len(seen)),
            )
        )
    return out


def categories(m: dict) -> list[str]:
    return sorted({e["category"] for e in m["events"]})


@pytest.fixture(scope="module")
def catalog():
    pkg = library.read_package(cim_package(CIM_8))
    return Catalog(pkg.models, pkg.version, "library")


def best_per_model(cands) -> list:
    best: dict = {}
    for c in cands:
        if c.model not in best or c.fit > best[c.model].fit:
            best[c.model] = c
    return sorted(best.values(), key=lambda c: -c.fit)


# --- value shapes -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values,shape",
    [
        (["192.0.2.1", "198.51.100.7", "203.0.113.9"], "ipv4"),
        (["2001:db8::1", "2001:db8::2"], "ipv6"),
        (["443", "53", "22", "3389"], "port"),
        (["00:1a:2b:3c:4d:5e", "00-1A-2B-3C-4D-5F"], "mac"),
        (["alice@example.com", "bob@example.com"], "email"),
        (["www.example.com", "mail.example.com"], "domain"),
        (["https://www.example.com/a", "http://api.example.com/b?x=1"], "url"),
        (["84657", "125607", "70000", "99999"], "number"),
        (["2026-10-20T08:00:03Z", "2026-10-20T08:01:03Z"], "timestamp"),
        (["allow", "deny", "allow", "deny"], "enum"),
        (["Port scan detected on host", "SQL injection attempt seen"], "text"),
    ],
)
def test_value_shape(values, shape):
    assert fit.value_shape(values) == shape


def test_misleading_names_do_not_change_the_shape():
    m = manifest("globex_misleading")
    by = {p.name: p for p in profiles(m)}
    assert by["user"].shape == "ipv4"  # named like a user, holds source IPs
    assert by["port"].shape == "ipv4"  # named like a port, holds destination IPs
    assert by["login"].shape in {"port", "number"}


def test_non_ascii_user_names_are_users_not_text():
    """UTF-16 and latin-1 fixtures carry user names such as zoë and renée."""
    assert fit.value_shape(["zoë", "jürgen", "ångström", "renée", "alice", "bob"]) in {
        "user",
        "enum",
    }


# --- ranking: the right model first on every fixture ---------------------------------------------


@pytest.mark.parametrize("name", [n for n in selectable() if manifest(n)["expected_model"]])
def test_fit_ranks_the_right_model_first(name, catalog):
    m = manifest(name)
    ranked = best_per_model(fit.score(profiles(m), categories(m), catalog))
    top = [(c.model, c.dataset, c.fit) for c in ranked[:3]]
    assert ranked[0].model == m["expected_model"], top
    assert ranked[0].fit >= MIN_FIT, top
    assert ranked[0].evidence


@pytest.mark.parametrize("name", [n for n in selectable() if not manifest(n)["expected_model"]])
def test_no_fit_fixtures_score_below_the_minimum(name, catalog):
    m = manifest(name)
    ranked = best_per_model(fit.score(profiles(m), categories(m), catalog))
    assert ranked[0].fit < MIN_FIT, [(c.model, c.dataset, c.fit) for c in ranked[:3]]


def test_score_only_returns_catalog_models(catalog):
    m = manifest("acme_dns")
    cands = fit.score(profiles(m), categories(m), catalog)
    assert {c.model for c in cands} <= set(catalog.models())
    assert all(0.0 <= c.fit <= 1.0 for c in cands)
    assert [c.fit for c in cands] == sorted((c.fit for c in cands), reverse=True)


def test_misleading_names_lose_to_values(catalog):
    m = manifest("globex_misleading")
    cands = fit.score(profiles(m), categories(m), catalog)
    nt = max(c.fit for c in cands if c.model == "Network_Traffic")
    auth = max(c.fit for c in cands if c.model == "Authentication")
    assert nt > auth
    best = next(c for c in cands if c.model == "Network_Traffic")
    # the IP-valued `user` field may fill src, never the CIM user field
    assert best.required_matched.get("user") != "user" or best.required_matched.get("src")


# --- selection bounds ---------------------------------------------------------------------------


def _plan(model, dataset, fields, enums=(), reason="values fit"):
    return cm.ModelChoice(
        model=model,
        dataset=dataset,
        fields=[cm.FieldPlan(cim_field=c, source_field=s, values=v) for c, s, v in fields],
        enums=[cm.EnumMap(cim_field=c, source_values=s, cim_value=v) for c, s, v in enums],
        reason=reason,
    )


def _sel(*choices, category="network_traffic", unseen=False, no_fit_reason=None):
    return cm.Selection(
        categories=[
            cm.CategoryChoice(
                category=category, models=list(choices), no_fit_reason=no_fit_reason, rejected=[]
            )
        ],
        reason_cites_unseen=unseen,
    )


NT_FIELDS = [
    ("action", "result", ["allow", "deny"]),
    ("bytes", "bytes", ["100"]),
    ("bytes_in", None, []),
    ("bytes_out", None, []),
    ("dest", "port", []),
    ("dest_port", "account", []),
    ("dvc", None, []),
    ("rule", None, []),
    ("src", "user", []),
    ("src_port", "login", []),
    ("transport", "proto", ["tcp", "udp"]),
    ("user", None, []),
    ("vendor_product", None, []),
]
NT_ENUMS = [("action", ["allow"], "allowed"), ("action", ["deny"], "blocked")]


@pytest.fixture
def misleading(catalog):
    m = manifest("globex_misleading")
    p = profiles(m)
    return p, fit.score(p, categories(m), catalog)


def check(sel, misleading, catalog, min_fit=0.0):
    p, cands = misleading
    return fit.check_selection(sel, p, cands, catalog, min_fit)


def test_a_plan_within_the_bounds_passes(misleading, catalog):
    sel = _sel(_plan("Network_Traffic", "All_Traffic", NT_FIELDS, NT_ENUMS))
    assert list(check(sel, misleading, catalog)) == []


def test_a_model_outside_the_catalog_is_refused(misleading, catalog):
    for model in ("Firewall_Magic", "authentication", "../Web"):
        sel = _sel(_plan(model, "All_Traffic", NT_FIELDS))
        assert check(sel, misleading, catalog), model


def test_a_dataset_outside_the_model_is_refused(misleading, catalog):
    sel = _sel(_plan("Network_Traffic", "DNS", NT_FIELDS, NT_ENUMS))
    assert check(sel, misleading, catalog)


def test_a_missing_source_field_is_refused(misleading, catalog):
    fields = [*NT_FIELDS[:-1], ("vendor_product", "vendor", ["Globex"])]
    problems = check(_sel(_plan("Network_Traffic", "All_Traffic", fields, NT_ENUMS)), misleading,
                     catalog)  # fmt: skip
    assert any("vendor" in p for p in problems)


def test_a_wrong_value_shape_is_refused(misleading, catalog):
    """`port` holds IP addresses: it can never be dest_port, whatever its name says."""
    fields = [(c, s, v) for c, s, v in NT_FIELDS if c not in ("dest", "dest_port")]
    fields += [("dest_port", "port", ["203.0.113.5"]), ("dest", "account", [])]
    problems = check(_sel(_plan("Network_Traffic", "All_Traffic", fields, NT_ENUMS)), misleading,
                     catalog)  # fmt: skip
    assert any("dest_port" in p for p in problems), problems


def test_a_field_not_in_the_model_is_refused(misleading, catalog):
    fields = [*NT_FIELDS, ("acme_score", "bytes", [])]
    assert check(_sel(_plan("Network_Traffic", "All_Traffic", fields, NT_ENUMS)), misleading,
                 catalog)  # fmt: skip


def test_a_required_field_without_a_plan_is_refused(misleading, catalog):
    fields = [f for f in NT_FIELDS if f[0] != "dest"]
    problems = check(_sel(_plan("Network_Traffic", "All_Traffic", fields, NT_ENUMS)), misleading,
                     catalog)  # fmt: skip
    assert any("dest" in p for p in problems)


def test_an_enum_value_outside_the_expected_values_is_refused(misleading, catalog):
    enums = [("action", ["allow"], "permitted"), ("action", ["deny"], "blocked")]
    problems = check(_sel(_plan("Network_Traffic", "All_Traffic", NT_FIELDS, enums)), misleading,
                     catalog)  # fmt: skip
    assert any("permitted" in p for p in problems)


def test_an_unmapped_enum_value_is_a_warning_with_its_count(misleading, catalog):
    enums = [("action", ["allow"], "allowed")]  # deny is seen but not mapped
    out = check(_sel(_plan("Network_Traffic", "All_Traffic", NT_FIELDS, enums)), misleading,
                catalog)  # fmt: skip
    assert list(out) == []
    deny = next(n for v, n in {p.name: p for p in misleading[0]}["result"].top if v == "deny")
    assert any("deny" in w and str(deny) in w for w in out.warnings), out.warnings


def test_below_min_fit_is_refused_unless_the_reason_cites_unseen_fields(misleading, catalog):
    sel = _sel(_plan("Network_Traffic", "All_Traffic", NT_FIELDS, NT_ENUMS))
    assert check(sel, misleading, catalog, min_fit=1.01)
    flagged = check(
        _sel(_plan("Network_Traffic", "All_Traffic", NT_FIELDS, NT_ENUMS), unseen=True),
        misleading,
        catalog,
        min_fit=1.01,
    )
    assert list(flagged) == [] and flagged.flagged


def test_no_fit_needs_a_reason(misleading, catalog):
    assert list(check(_sel(no_fit_reason="boiler telemetry"), misleading, catalog)) == []
    assert check(_sel(no_fit_reason=None), misleading, catalog)
    assert check(_sel(no_fit_reason="   "), misleading, catalog)


def test_every_category_is_bounded(misleading, catalog):
    """A bad choice in a second category is caught even when the first is fine."""
    good = _plan("Network_Traffic", "All_Traffic", NT_FIELDS, NT_ENUMS)
    sel = cm.Selection(
        categories=[
            cm.CategoryChoice(category="a", models=[good], no_fit_reason=None, rejected=[]),
            cm.CategoryChoice(
                category="b",
                models=[_plan("Bogus", "Bogus", [])],
                no_fit_reason=None,
                rejected=[],
            ),
        ],
        reason_cites_unseen=False,
    )
    assert check(sel, misleading, catalog)


# --- constraints an add-on must be able to produce (appsec P17c-L4) ------------------------------


def _tiny_catalog(child_constraint: str, root_constraint: str = "tag=acme") -> Catalog:
    fields = {
        "action": library.Field(recommended=True),
        "result": library.Field(),
        "src": library.Field(recommended=True),
    }
    model = library._build(
        "Acme",
        [("Acme", None, [root_constraint], fields), ("Child", "Acme", [child_constraint], {})],
    )
    return Catalog({"Acme": model}, "8.5.0", "library")


def _tiny_check(constraint, plan, root_constraint="tag=acme"):
    profiles = [
        fit.FieldProfile("act", 1.0, 2, [("failure", 3), ("success", 2)], "enum"),
        fit.FieldProfile("ip", 1.0, 5, [("192.0.2.1", 5)], "ipv4"),
    ]
    sel = _sel(_plan("Acme", "Child", plan), category="authentication")
    cat = _tiny_catalog(constraint, root_constraint)
    return list(fit.check_selection(sel, profiles, fit.score(profiles, [], cat), cat, 0.0))


PLAN = [("action", "act", []), ("src", "ip", [])]


def test_a_producible_constraint_passes():
    assert _tiny_check('action="failure"', PLAN) == []
    assert _tiny_check('action="failure" OR result="failure"', PLAN) == []
    assert _tiny_check("action=*", PLAN, "(`cim_Acme_indexes`) tag=acme NOT (x=1)") == []


@pytest.mark.parametrize(
    "constraint",
    [
        "`acme_macro` action=*",
        "eventtype=acme_login",
        "action=* | where 1=1",
        "action=* [search index=main]",
        "tag::src=trusted",
        "action=* somebareword",
    ],
)
def test_a_constraint_an_addon_cannot_produce_is_refused(constraint):
    problems = _tiny_check(constraint, PLAN)
    assert any("cannot" in p or "constraint" in p for p in problems), problems


def test_an_or_constraint_with_no_side_in_the_plan_is_refused():
    plan = [("action", None, []), ("src", "ip", [])]
    problems = _tiny_check('action="failure" OR result="failure"', plan)
    assert any("no side of the Child constraint" in p for p in problems), problems


# --- enum fields from any source shape, free-text fields --------------------------------------


def _sev_catalog() -> Catalog:
    fields = {
        "severity": library.Field(recommended=True, expected_values=["critical", "high", "low"]),
        "signature": library.Field(recommended=True),
        "src_port": library.Field(recommended=True),
    }
    return Catalog(
        {"IDS": library._build("IDS", [("IDS", None, ["tag=ids"], fields)])}, "8.5.0", "library"
    )


SEV = fit.FieldProfile("sev", 1.0, 3, [("1", 4), ("5", 3), ("9", 2)], "number")
SIG = fit.FieldProfile("name", 1.0, 3, [("ET SCAN Nmap probe from host", 3)], "text")
WORD = fit.FieldProfile("word", 1.0, 2, [("alpha", 2), ("beta", 1)], "enum")


def _sev_check(fields, enums=()):
    cat = _sev_catalog()
    profiles = [SEV, SIG, WORD]
    sel = _sel(_plan("IDS", "IDS", fields, enums), category="intrusion_detection")
    return fit.check_selection(sel, profiles, fit.score(profiles, [], cat), cat, 0.0)


def test_a_numeric_severity_with_an_enum_map_is_accepted_and_gaps_warned():
    out = _sev_check(
        [("severity", "sev", []), ("signature", "name", []), ("src_port", None, [])],
        [("severity", ["9"], "critical"), ("severity", ["5"], "high")],
    )
    assert list(out) == []
    assert any("'1' (4 events)" in w for w in out.warnings), out.warnings


def test_an_enum_field_without_a_map_or_matching_values_is_refused():
    out = _sev_check([("severity", "sev", []), ("signature", "name", []), ("src_port", None, [])])
    assert any("severity <- sev has number values" in p for p in out), list(out)


def test_type_checks_still_hold_for_typed_fields():
    out = _sev_check([("severity", None, []), ("signature", "name", []), ("src_port", "word", [])])
    assert any("src_port <- word" in p for p in out), list(out)
