"""CIM definitions. `library.py` reads uploaded Splunk_SA_CIM packages, `catalog.py` serves one
CIM version to the gate and the Validator, `fit.py` scores and bounds model selection.

The v1 functions below read the bundled test fixture cim_spec.json (`catalog.bundled()`).

Required fields are each root dataset's "recommended" fields; allowed values are the model's
"expected_values". The model never chooses either.
"""

import json
from functools import cache
from pathlib import Path

SPEC = Path(__file__).parent / "cim_spec.json"
ROOT = {"Authentication": "Authentication", "Network_Traffic": "All_Traffic", "Web": "Web"}
# Tags each model's root constraint searches for; eventtypes get these, chosen by code.
TAGS = {
    "Authentication": ["authentication"],
    "Network_Traffic": ["network", "communicate"],
    "Web": ["web", "proxy"],
}
# Child datasets checked against manifest truth: (dataset, CIM field, value).
CHILDREN = {
    "Authentication": [
        ("Failed_Authentication", "action", "failure"),
        ("Successful_Authentication", "action", "success"),
    ],
    "Network_Traffic": [
        ("Allowed_Traffic", "action", "allowed"),
        ("Blocked_Traffic", "action", "blocked"),
    ],
    "Web": [],
}
CATEGORY_MODEL = {
    "authentication": "Authentication",
    "network_traffic": "Network_Traffic",
    "web": "Web",
}


@cache
def spec() -> dict:
    return json.loads(SPEC.read_text(encoding="utf-8"))


def bundled():
    """The bundled catalog (cim_spec.json); the v1 functions below read it."""
    from parsemaxxing.cim_spec.catalog import bundled as _bundled

    return _bundled()


def root_fields(model: str) -> dict[str, dict]:
    return {
        f: {"recommended": d.recommended, "expected_values": d.expected_values}
        for f, d in bundled().root_fields(model).items()
    }


def required(model: str) -> list[str]:
    return bundled().required(model)


def expected_values(model: str) -> dict[str, list[str]]:
    return bundled().expected_values(model)


def known_fields(model: str) -> set[str]:
    return bundled().known_fields(model)


def summary(model: str) -> str:
    """Compact text for the CIM mapper's prompt (v1 wording: the v1 tags per model)."""
    vals = expected_values(model)
    fields = root_fields(model)
    lines = [f"{model} (root dataset {ROOT[model]}, tags {', '.join(TAGS[model])}):"]
    for f in sorted(fields):
        rec = " (required)" if fields[f]["recommended"] else ""
        allowed = f" allowed: {', '.join(vals[f])}" if f in vals and len(vals[f]) <= 12 else ""
        lines.append(f"  {f}{rec}{allowed}")
    return "\n".join(lines)
