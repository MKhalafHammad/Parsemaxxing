"""Tenant base search for MSP shared environments (design 7.1, threats T16.1, T16.2, T16.5).

Splunk does not separate customers on shared search heads; this code does. Every search run
for a customer starts with a code-owned base search on one concrete index from that customer's
allowlist; anything else is refused before a search exists. The pipeline after it goes through
the v1 search guard (command allowlist, no subsearches or macros, row cap).
"""

import re
from fnmatch import fnmatchcase
from functools import cache

from parsemaxxing.tools.search_guard import MAX_ROWS, SearchRefused, check_pipeline

__all__ = ["SearchRefused", "allowlist", "conflicts", "tenant_search"]

PLACEHOLDER = "<client>"
CUSTOMER = re.compile(r"[a-z0-9-]{2,32}")
# Allowlist entries: Splunk index characters plus *, starting with a letter or digit (so never
# _internal, _audit or a bare *), and at least one literal character.
ENTRY = re.compile(r"[a-z0-9][a-z0-9_*-]{0,79}")
INDEX = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
SOURCETYPE = re.compile(r"[A-Za-z0-9_:.-]{1,128}")
# Index selection belongs to the base search only, even where a later filter could not widen it.
INDEX_TERM = re.compile(r"\bindex(es)?\b", re.IGNORECASE)


# Indexes Splunk or common apps share across tenants (P17-L5); internal _* indexes are already
# refused by ENTRY. No allowlist entry may name or match one of these.
SHARED = (
    "main",
    "default",
    "summary",
    "history",
    "lastchanceindex",
    "splunklogger",
    "notable",
    "notable_summary",
    "risk",
    "threat_activity",
    "cim_modactions",
    "audit_summary",
    "endpoint_summary",
    "ioc",
    "sequenced_events",
    "whois",
    "ba_test",
)


def _entry(value: str) -> str:
    if not ENTRY.fullmatch(value):
        raise ValueError(f"index allowlist entry {value!r} is not a valid index name or pattern")
    shared = next((s for s in SHARED if _overlap(value, s)), None)
    if shared:
        raise ValueError(f"index allowlist entry {value!r} matches the shared index {shared}")
    return value


def allowlist(pattern: str, customer: str, exceptions: list[str] | None = None) -> list[str]:
    """A customer's index allowlist: the convention with <client> filled in, plus exceptions."""
    if pattern.count(PLACEHOLDER) != 1:
        raise ValueError("the index pattern must contain <client> exactly once")
    if not CUSTOMER.fullmatch(customer):
        raise ValueError("invalid customer id")
    entries = [_entry(pattern.replace(PLACEHOLDER, customer))]
    entries += [_entry(e) for e in exceptions or []]
    return list(dict.fromkeys(entries))


def tenant_search(allow: list[str], index: str, sourcetype: str, pipeline: str = "") -> str:
    """The full SPL for one customer: base search on one allowlisted index, checked pipeline,
    row cap. SearchRefused before any search otherwise."""
    if not INDEX.fullmatch(index or ""):
        raise SearchRefused("the index must be one concrete index name (no wildcards)")
    try:
        entries = [_entry(a) for a in allow]
    except ValueError:
        raise SearchRefused("the customer's index allowlist is invalid") from None
    if not any(fnmatchcase(index, a) for a in entries):
        raise SearchRefused(f"index {index} is not in this customer's allowlist")
    if not SOURCETYPE.fullmatch(sourcetype or ""):
        raise SearchRefused("invalid sourcetype name")
    if INDEX_TERM.search(pipeline):
        raise SearchRefused("the pipeline must not name indexes; the base search is fixed")
    pipeline = check_pipeline(pipeline)
    base = f'search index={index} sourcetype="{sourcetype}"'
    return f"{base} {pipeline} | head {MAX_ROWS}".replace("  ", " ")


@cache
def _overlap(a: str, b: str) -> bool:
    """Can one index name match both * patterns?"""
    if not a or not b:
        return a.strip("*") == "" and b.strip("*") == ""
    if a[0] == "*":
        return _overlap(a[1:], b) or _overlap(a, b[1:])
    if b[0] == "*":
        return _overlap(a, b[1:]) or _overlap(a[1:], b)
    return a[0] == b[0] and _overlap(a[1:], b[1:])


def conflicts(
    pattern: str, customers: list[str], exceptions: dict[str, list[str]] | None = None
) -> list[dict]:
    """Pairs of customers whose allowlists can match the same index (refused, T16.5)."""
    exceptions = exceptions or {}
    lists = {c: allowlist(pattern, c, exceptions.get(c)) for c in customers}
    found = []
    names = sorted(lists)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            for ea in lists[a]:
                for eb in lists[b]:
                    if _overlap(ea, eb):
                        found.append({"customers": [a, b], "entries": [ea, eb]})
    return found
