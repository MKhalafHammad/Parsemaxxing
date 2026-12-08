"""Data model fit score and selection bounds (design 7.16 steps 2 and 4). Code only, no AI.

Every extracted field gets a value profile (coverage, distinct count, top values, value shape).
Each data model dataset is scored by how many of its required fields have a source field whose
values have the shape the CIM field needs, whether its constraint's field terms can be met, and
whether enum fields can map onto expected values. Field names only break ties; values decide.
`check_selection` then bounds the CIM mapper's choice.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from parsemaxxing.cim_spec.catalog import (
    Catalog,
    constraint_alternatives,
    constraint_terms,
    unproducible,
)
from parsemaxxing.guardrails.search_time import APPROVED_CONSTANTS

if TYPE_CHECKING:  # agents-ai owns the schema; duck typing keeps import order free
    from parsemaxxing.agents.cim_mapper import Selection

SHAPES = (
    "ipv4",
    "ipv6",
    "port",
    "mac",
    "email",
    "domain",
    "url",
    "user",
    "number",
    "timestamp",
    "enum",
    "text",
)
MAC = re.compile(r"[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}|[0-9A-Fa-f]{4}(?:\.[0-9A-Fa-f]{4}){2}")
EMAIL = re.compile(r"[^@\s]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
URL = re.compile(r"(?:[a-z][a-z0-9+.-]{1,9}://|/)[^\s]*", re.IGNORECASE)
# Lowercase top-level label: a Java class (com.example.billing.Scheduler) is not a domain.
DOMAIN = re.compile(r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[a-z]{2,24}")
NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")
TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?.*|\d{10}(?:\.\d+)?|"
    r"[A-Z][a-z]{2} [ \d]?\d \d{2}:\d{2}:\d{2}.*"
)
WORD = re.compile(r"[\w.-]{1,40}")  # \w: non-ASCII names such as zoë are words too
USER = re.compile(r"(?:[\w.-]{1,64}\\)?[\w.$-]{1,64}")
ENUM_MAX = 20
# Small integers count as ports only when they are ports seen in practice; otherwise a line
# count or a level (1, 7) would look like a port.
WELL_KNOWN_PORTS = {
    20,
    21,
    22,
    23,
    25,
    53,
    67,
    68,
    69,
    80,
    88,
    110,
    111,
    123,
    135,
    137,
    138,
    139,
    143,
    161,
    162,
    179,
    389,
    443,
    445,
    465,
    500,
    514,
    515,
    587,
    636,
    853,
    873,
    989,
    990,
    993,
    995,
}
# What a CIM field needs, by CIM field name and type. These are the CIM's own field names (the
# definitions), never the source's.
IP_LIKE = {"ipv4", "ipv6", "domain"}
NEEDS: list[tuple[re.Pattern, set[str]]] = [
    (re.compile(r"(?:^|_)mac$"), {"mac"}),
    (re.compile(r"(?:^|_)port$"), {"port"}),
    (
        re.compile(r"^(?:src|dest|dvc|src_ip|dest_ip|dvc_ip|ip|src_host|dest_host|dvc_host)$"),
        IP_LIKE | {"user"},
    ),
    (
        re.compile(r"(?:^|_)(?:user|src_user|user_name|recipient|sender)$"),
        {"user", "email", "enum"},
    ),
    (re.compile(r"^url$|_url$"), {"url"}),
    (re.compile(r"_domain$"), {"domain"}),
    (
        re.compile(
            r"^(?:bytes|bytes_in|bytes_out|packets|packets_in|packets_out|duration|count"
            r"|response_time|session_id|signature_id)$"
        ),
        {"number", "port"},
    ),
    # Free-text CIM fields: a signature or reason is often a sentence (text shape).
    (
        re.compile(
            r"^(?:signature|description|reason|message|subject|category|rule|process|command"
            r"|file_name|file_path|http_user_agent)$"
        ),
        set(SHAPES),
    ),
]


@dataclass
class FieldProfile:
    name: str
    coverage: float  # share of events with the field, 0..1
    distinct: int
    top: list[tuple[str, int]]
    shape: str


@dataclass
class Candidate:
    model: str
    dataset: str
    fit: float
    evidence: list[str] = field(default_factory=list)
    required_matched: dict[str, str] = field(default_factory=dict)


def _one(v: str) -> str:
    v = v.strip()
    try:
        ip = ipaddress.ip_address(v)
        return "ipv4" if ip.version == 4 else "ipv6"
    except ValueError:
        pass
    if MAC.fullmatch(v):
        return "mac"
    if EMAIL.fullmatch(v):
        return "email"
    if URL.fullmatch(v) and ("://" in v or v.startswith("/")):
        return "url"
    if v.isdigit() and int(v) <= 65535:
        return "port" if int(v) >= 1024 or int(v) in WELL_KNOWN_PORTS else "small"
    if NUMBER.fullmatch(v):
        return "number"
    if TIMESTAMP.fullmatch(v):
        return "timestamp"
    if DOMAIN.fullmatch(v) and not v.replace(".", "").isdigit():
        return "domain"
    if WORD.fullmatch(v):
        return "word"
    if USER.fullmatch(v):
        return "user"
    return "text"


def value_shape(values: list[str], distinct: int | None = None) -> str:
    """The shape of at least 80% of the non-empty values; words are enum when few, else user."""
    vals = [v for v in values if isinstance(v, str) and v.strip()]
    if not vals:
        return "text"
    shapes = [_one(v) for v in vals]
    n = len(shapes)
    for s in ("ipv4", "ipv6", "mac", "email", "url", "port", "number", "timestamp", "domain"):
        if sum(x == s for x in shapes) >= 0.8 * n:
            return s
    ints = sum(x in ("port", "small") for x in shapes)
    if ints >= 0.8 * n and sum(x == "port" for x in shapes) >= 0.5 * n:
        return "port"
    if sum(x in ("port", "small", "number") for x in shapes) >= 0.8 * n:
        return "number"
    if sum(x in ("ipv4", "ipv6") for x in shapes) >= 0.8 * n:
        return "ipv4"
    if sum(x in ("word", "user", "port", "small") for x in shapes) >= 0.8 * n:
        few = (distinct if distinct is not None else len(set(vals))) <= ENUM_MAX
        all_words = all(x in ("word", "port", "small") for x in shapes)
        return "enum" if few and all_words else "user"
    return "text"


def profiles_from_fieldsummary(rows: list[dict], total: int) -> list[FieldProfile]:
    """FieldProfiles from `fieldsummary` rows (field, count, distinct_count, values JSON)."""
    from parsemaxxing.formats.safe import UnsafeInput, parse_json

    out = []
    for r in rows:
        name = r.get("field")
        if not isinstance(name, str) or name.startswith("_") or name in {"t", "pmx_raw"}:
            continue
        try:
            raw_vals = parse_json(r.get("values") or "[]", max_depth=4, max_bytes=256 * 1024)
        except UnsafeInput:
            raw_vals = []
        top = [
            (str(v.get("value")), int(v.get("count") or 0))
            for v in raw_vals
            if isinstance(v, dict) and v.get("value") is not None
        ]
        distinct = int(r.get("distinct_count") or len(top))
        out.append(
            FieldProfile(
                name,
                min(1.0, int(r.get("count") or 0) / max(total, 1)),
                distinct,
                top,
                value_shape([v for v, _ in top], distinct),
            )
        )
    return out


def needs(cim_field: str, expected: list[str], cim_type: str = "string") -> set[str]:
    """The source value shapes that fit a CIM field."""
    if expected:
        return {"enum", "port", "number"} if all(v.isdigit() for v in expected) else {"enum"}
    if cim_type == "ipv4":
        return {"ipv4", "ipv6"}
    if cim_type == "number":
        return {"number", "port"}
    for pattern, shapes in NEEDS:
        if pattern.search(cim_field):
            return shapes
    return set(SHAPES) - {"text"}


GENERIC = set(SHAPES) - {"text"}


def strength(cim_field: str, spec, p: FieldProfile) -> float:
    """1 for a strong fit; 0.5 for a weak one (an enum with no value in common with the expected
    values yet, a user field with only a few word values, a host name as src/dest); 0.25 for a
    field that accepts any value; 0 for none."""
    ok = needs(cim_field, spec.expected_values, spec.type)
    if p.shape not in ok or p.coverage <= 0:
        return 0.0
    if spec.expected_values:
        return 1.0 if _maps(spec.expected_values, p) else 0.5
    if ok >= GENERIC:
        return 0.25  # any value fits: weak evidence
    if (p.shape == "enum" and "user" in ok) or (ok >= IP_LIKE and p.shape not in IP_LIKE):
        return 0.5  # a few words as users, a host name as src/dest
    return 1.0


def _hint(cim_field: str, source: str) -> int:
    s, c = source.lower(), cim_field.lower()
    return 2 if s == c else 1 if c in s or s in c else 0


def _near(a: str, b: str) -> bool:
    """Same value, or the same word in another form (create/created, failed/failure)."""
    a, b = a.lower(), b.lower()
    if a == b:
        return True
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n >= 4 and n >= min(len(a), len(b)) - 3


def _maps(expected: list[str], profile: FieldProfile) -> int:
    """How many of the source's seen values equal, or nearly equal, an expected value."""
    return sum(1 for v, _ in profile.top if any(_near(v, e) for e in expected))


def _terms_ok(
    terms: list[str], matched: dict, profiles: dict[str, FieldProfile], fields: dict
) -> list[str]:
    """Constraint field terms that no mapped source field can satisfy. A value term on a field
    with expected values counts as met: the enum mapping produces it."""
    bad = []
    for term in terms:
        f, _, value = (p.strip().strip('"') for p in term.partition("="))
        src = matched.get(f)
        if src is None or src not in profiles:
            bad.append(term)
        elif (
            value != "*"
            and not (f in fields and fields[f].expected_values)
            and not any(v == value for v, _ in profiles[src].top)
        ):
            bad.append(term)
    return bad


def score(profiles: list[FieldProfile], categories: list[str], catalog: Catalog) -> list[Candidate]:
    """Every dataset of every model in the catalog, best fit first."""
    by_name = {p.name: p for p in profiles}
    out = []
    for model in catalog.models():
        for dataset in sorted(catalog.model(model).datasets):
            out.append(_score_one(model, dataset, by_name, catalog, categories))
    out.sort(key=lambda c: (-c.fit, c.model, c.dataset))
    return out


FIELD_WEIGHT = 0.75
CONSTANTS = APPROVED_CONSTANTS
TOKEN = re.compile(r"[a-z0-9]+")


def _category_fit(
    categories: list[str], model: str, dataset: str, catalog: Catalog
) -> tuple[float, str]:
    """How well the Profiler's event categories name the tags this dataset needs (a hint, a
    quarter of the score): the share of a category's words found in the model's name, the
    dataset chain's names and the tags."""
    words = set(TOKEN.findall(model.lower())) | set(
        w for t in catalog.tags(model, dataset) for w in TOKEN.findall(t.lower())
    )
    for ds in _chain(catalog, model, dataset):
        words |= set(TOKEN.findall(ds.name.lower()))
    best, which = 0.0, ""
    for cat in categories:
        toks = set(TOKEN.findall(cat.lower()))
        share = len(toks & words) / len(toks) if toks else 0.0
        if share > best:
            best, which = share, cat
    return best, (f"category {which} names its tags or model" if which else "")


def _score_one(
    model: str, dataset: str, by_name: dict, catalog: Catalog, categories: list[str]
) -> Candidate:
    root = catalog.root(model, dataset)
    fields = catalog.root_fields(model, dataset)
    required = catalog.required(model, dataset)
    evidence: list[str] = []
    matched: dict[str, str] = {}
    used: set[str] = set()
    # One global greedy pass: strongest fit first, then the name hint, then the narrowest need,
    # so bytes does not take the only port and an any-shape field takes what is left.
    pairs = sorted(
        (
            -strength(f, fields[f], p),
            -_hint(f, p.name),
            len(needs(f, fields[f].expected_values, fields[f].type)),
            -p.coverage,
            f,
            p.name,
        )
        for f in required
        if f not in CONSTANTS
        for p in by_name.values()
        if strength(f, fields[f], p)
    )
    for _, _, _, _, f, name in pairs:
        if f in matched or name in used:
            continue
        p = by_name[name]
        matched[f] = name
        used.add(name)
        evidence.append(f"{f} <- {name} ({p.shape}: {', '.join(v for v, _ in p.top[:3])})")
    evidence += [f"{f}: no source field with fitting values" for f in required if f not in matched]
    # Constant-by-design fields (vendor_product, dvc, ...) are set by the add-on, not found in
    # the source.
    # A field that accepts any value says little either way: half weight in the denominator.
    weight = {
        f: 0.5 if needs(f, fields[f].expected_values, fields[f].type) >= GENERIC else 1.0
        for f in required
        if f not in CONSTANTS
    }
    total = sum(
        weight[f] * min(1.0, 2 * strength(f, fields[f], by_name[name]))
        if weight[f] < 1
        else strength(f, fields[f], by_name[name])
        for f, name in matched.items()
        if f in weight
    )
    field_fit = total / sum(weight.values()) if weight else 0.0
    if not required:
        evidence.append(f"{root} has no required fields")
    tag_fit, why = _category_fit(categories, model, dataset, catalog)
    if why:
        evidence.append(why)
    fit = FIELD_WEIGHT * field_fit + (1 - FIELD_WEIGHT) * tag_fit
    terms = [t for ds in _chain(catalog, model, dataset) for t in constraint_terms(ds.constraint)]
    bad = _terms_ok(terms, matched, by_name, fields)
    if bad:
        fit *= 0.5
        evidence.append(f"constraint terms not produced by the source: {', '.join(bad)}")
    for f, spec in fields.items():
        if (
            f in matched
            and spec.expected_values
            and _maps(spec.expected_values, by_name[matched[f]])
        ):
            evidence.append(f"{f} values already match expected values")
    return Candidate(model, dataset, round(fit, 3), evidence, matched)


def _chain(catalog: Catalog, model: str, dataset: str):
    m = catalog.model(model)
    ds = m.datasets[dataset]
    while ds is not None:
        yield ds
        ds = m.datasets.get(ds.parent) if ds.parent else None


class SelectionCheck(list):
    """The problems (a refusal when non-empty), plus warnings and flags for the report."""

    def __init__(self) -> None:
        super().__init__()
        self.warnings: list[str] = []
        self.flagged: list[str] = []


TAG_NAME = re.compile(r"[a-z0-9_:-]{1,64}")


def check_selection(
    sel: Selection,
    profiles: list[FieldProfile],
    candidates: list[Candidate],
    catalog: Catalog,
    min_fit: float,
) -> SelectionCheck:
    """Design 7.16 step 4. Empty means the selection is within bounds."""
    out = SelectionCheck()
    by_name = {p.name: p for p in profiles}
    fits = {(c.model, c.dataset): c.fit for c in candidates}
    for cat in sel.categories:
        if not cat.models:
            if not (cat.no_fit_reason or "").strip():
                out.append(f"category {cat.category}: no model chosen and no reason given")
            continue
        for mc in cat.models:
            where = f"category {cat.category}, {mc.model}"
            if mc.model not in catalog.models():
                out.append(f"{where}: not a data model of CIM {catalog.version}")
                continue
            datasets = catalog.model(mc.model).datasets
            dataset = mc.dataset or catalog.root(mc.model)
            if dataset not in datasets:
                out.append(f"{where}: no dataset {dataset}")
                continue
            fit = fits.get((mc.model, dataset), 0.0)
            if fit < min_fit:
                if sel.reason_cites_unseen:
                    out.flagged.append(
                        f"{where}.{dataset}: fit {fit:.2f} below {min_fit:.2f}; the reason cites "
                        "fields the score could not see"
                    )
                else:
                    out.append(
                        f"{where}.{dataset}: fit {fit:.2f} is below the minimum {min_fit:.2f}"
                    )
            bad_tags = [t for t in catalog.tags(mc.model, dataset) if not TAG_NAME.fullmatch(t)]
            if bad_tags:
                out.append(f"{where}: required tags {bad_tags} cannot be produced by an eventtype")
            for ds in _chain(catalog, mc.model, dataset):
                if left := unproducible(ds.constraint):
                    out.append(
                        f"{where}: the {ds.name} constraint needs {' '.join(left)[:200]}, "
                        "which an add-on cannot produce"
                    )
            _check_fields(out, where, mc, dataset, by_name, catalog)
    return out


def _check_fields(out, where, mc, dataset, by_name, catalog) -> None:
    fields = catalog.root_fields(mc.model, dataset)
    known = catalog.known_fields(mc.model, dataset)
    planned = {}
    for fp in mc.fields:
        if fp.cim_field not in known:
            out.append(f"{where}: {fp.cim_field} is not a field of {dataset}")
            continue
        planned[fp.cim_field] = fp.source_field
        if fp.source_field is None:
            continue
        p = by_name.get(fp.source_field)
        if p is None:
            out.append(f"{where}: source field {fp.source_field} does not exist")
            continue
        spec = fields.get(fp.cim_field) or catalog.dataset(mc.model, dataset).fields[fp.cim_field]
        ok = needs(fp.cim_field, spec.expected_values, spec.type)
        if spec.expected_values and (
            any(e.cim_field == fp.cim_field for e in mc.enums)
            or (p.top and all(v in spec.expected_values for v, _ in p.top))
        ):
            ok = set(SHAPES)  # an enum map (or the values themselves) yields the expected values
        if p.shape not in ok:
            out.append(
                f"{where}: {fp.cim_field} <- {fp.source_field} has {p.shape} values, "
                f"the CIM field needs {'/'.join(sorted(ok))}"
            )
        seen = {v for v, _ in p.top}
        unseen = [v for v in fp.values if v not in seen]
        if unseen and len(p.top) < p.distinct:
            continue  # only the top values are known; the rest may be real
        if unseen:
            out.warnings.append(f"{where}: values {unseen[:5]} of {fp.source_field} were not seen")
    terms = [
        t for ds in _chain(catalog, mc.model, dataset) for t in constraint_terms(ds.constraint)
    ]
    for term in _terms_ok(terms, planned, by_name, fields):
        out.append(f"{where}: the {dataset} constraint {term} cannot be met by the field plan")
    for ds in _chain(catalog, mc.model, dataset):
        sides = constraint_alternatives(ds.constraint)
        if sides and all(side and _terms_ok(side, planned, by_name, fields) for side in sides):
            out.append(
                f"{where}: no side of the {ds.name} constraint {ds.constraint[:200]!r} can be "
                "met by the field plan"
            )
    for f in catalog.required(mc.model, dataset):
        if f not in planned:
            out.append(
                f"{where}: required field {f} has no plan (a source field or 'not in source')"
            )
    for f, allowed in catalog.expected_values(mc.model, dataset).items():
        maps = [e for e in mc.enums if e.cim_field == f]
        for e in maps:
            if e.cim_value not in allowed:
                out.append(f"{where}: {f}={e.cim_value!r} is not an expected value")
        src = planned.get(f)
        if src is None or src not in by_name:
            continue
        covered = {v for e in maps for v in e.source_values} | set(allowed)
        for v, n in by_name[src].top:
            if v not in covered:
                out.warnings.append(f"{where}: {src} value {v!r} ({n} events) maps to no {f} value")
