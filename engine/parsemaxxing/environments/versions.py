"""Supported Splunk Enterprise versions and the CIM compatibility table (design 7.1, D10).

The one place in code for both; docs/setup.md carries the same table.
"""

import re

# Lab-probed releases; a new one is added only after its probes pass.
SUPPORTED = ("10.2", "10.4", "10.6")
MIN = (10, 2)
# (from Splunk major.minor, minimum Splunk_SA_CIM), newest first.
CIM_MINIMUM = (((10, 7), "8.5.0"), ((10, 2), "6.3.0"))
# Splunk_SA_CIM versions the CIM library accepts: from (inclusive) .. to (exclusive).
CIM_ACCEPTED = ((6, 3, 0), (9, 0, 0))


def parse(v: str | None) -> tuple[int, ...]:
    """'10.2.1' -> (10, 2, 1); trailing build text is ignored; () if unreadable."""
    # Bounded parts (P17-L3): a long version string never reaches the database checks.
    m = re.match(r"\s*(\d{1,3}(?:\.\d{1,4}){0,3})(?!\.?\d)", v or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def _label(v: str | None) -> str:
    """The version as shown in a message: only its parsed numbers, never raw server text."""
    return ".".join(map(str, parse(v)))


def unsupported(v: str | None) -> str | None:
    """None if this Splunk Enterprise version is supported, else the D10 message."""
    parsed = parse(v)
    if not parsed:
        return "Splunk Enterprise version could not be read; Parsemaxxing supports 10.2 and later"
    if parsed[:2] < MIN:
        return (
            f"Splunk Enterprise {_label(v)} is not supported; Parsemaxxing supports 10.2 and later"
        )
    return None


def cim_minimum(splunk_v: str | None) -> str:
    """The minimum Splunk_SA_CIM for a Splunk version (6.3.0 for 10.2-10.6, 8.5.0 for 10.7+)."""
    mm = parse(splunk_v)[:2]
    return next((m for since, m in CIM_MINIMUM if mm >= since), CIM_MINIMUM[-1][1])


def cim_problem(splunk_v: str | None, cim_v: str | None) -> str | None:
    """None if CIM work may run here, else why not (naming the minimum). Parsing-only runs
    are not affected by this answer."""
    problem = unsupported(splunk_v)
    if problem:
        return problem
    minimum = cim_minimum(splunk_v)
    if not parse(cim_v):
        return (
            f"Splunk_SA_CIM version unknown; Splunk Enterprise {_label(splunk_v)} needs "
            f"{minimum} or later"
        )
    if parse(cim_v) < parse(minimum):
        return (
            f"Splunk_SA_CIM {_label(cim_v)} is below the minimum {minimum} for Splunk Enterprise "
            f"{_label(splunk_v)}; the CIM stage is blocked until it is upgraded"
        )
    return None


def cim_unaccepted(v: str | None) -> str | None:
    """None if the CIM library accepts this Splunk_SA_CIM version (x.y.z), else why not."""
    if not isinstance(v, str) or not re.fullmatch(r"\d{1,3}\.\d{1,4}\.\d{1,4}", v):
        return "Splunk_SA_CIM version must be x.y.z"
    low, high = CIM_ACCEPTED
    if not low <= parse(v) < high:
        return (
            f"Splunk_SA_CIM {v} is outside the supported range "
            f"{'.'.join(map(str, low))} to below {'.'.join(map(str, high))}"
        )
    return None


def mismatch(sandbox_v: str | None, prod_v: str | None) -> bool:
    """True if sandbox and production differ in major.minor (or either is unknown)."""
    a, b = parse(sandbox_v)[:2], parse(prod_v)[:2]
    return not a or not b or a != b
