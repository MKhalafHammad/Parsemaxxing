"""Final gate over the complete add-on, run by code just before every package build.

The per-stage gates check what an agent proposed; this one checks what will actually be written,
so a bug or a gap in a stage gate cannot ship a forbidden setting (defence in depth). Keys are
matched after Unicode normalisation (NFKC) and case-folding; anything not on an allowlist is
refused, so lookalike characters and new spellings fail closed.
"""

import re
import unicodedata

from parsemaxxing import cim_spec
from parsemaxxing.guardrails import search_time
from parsemaxxing.guardrails.index_time import ALLOWED as INDEX_TIME
from parsemaxxing.guardrails.index_time import GuardrailBlock, linemerge_rule
from parsemaxxing.ta_builder.naming import require_sourcetype, stanza_prefix

CONF_FILES = {"props", "transforms", "eventtypes", "tags"}
# props keys: exact index-time keys plus search-time class prefixes. Nothing else.
PROPS_EXACT = {k.upper() for k in INDEX_TIME} | {"KV_MODE"}
PROPS_PREFIXES = ("EXTRACT-", "REPORT-", "FIELDALIAS-", "EVAL-")
TRANSFORM_KEYS = {"DELIMS", "FIELDS"}  # the only transform keys any stage generates
# Exactly what search_time.extraction writes: one quoted delimiter, quoted field names.
DELIMS_VALUES = {f'"{d}"' for d in search_time.DELIMS}
QUOTED_FIELD = re.compile(r'"([A-Za-z][A-Za-z0-9_]{0,63})"')
# Named only for clearer block reasons; the allowlists above already refuse them.
FORBIDDEN = re.compile(
    r"^(TRANSFORMS-|SEDCMD-|LOOKUP-|INGEST_EVAL|DEST_KEY|WRITE_META|_TCP_ROUTING|_SYSLOG_ROUTING"
    r"|_METADATA|CLONE_SOURCETYPE|SOURCE_KEY|UNARCHIVE_CMD|INVALID_CAUSE|NO_BINARY_CHECK"
    r"|PREAMBLE_REGEX|FIELD_HEADER_REGEX|INDEXED_EXTRACTIONS)",
    re.IGNORECASE,
)
FORMAT_BLOCK = re.compile(r"_meta|metadata|queue|nullqueue|_tcp_routing", re.IGNORECASE)
CORE_TARGETS = search_time.CORE
ALIAS_TARGETS = re.compile(r"\bAS(?:NEW)?\s+(\S+)", re.IGNORECASE)


def norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip()


def _key(key: str, where: str) -> str:
    k = norm(key)
    if k != key or not k.isascii():
        raise GuardrailBlock(f"{where}: key {key!r} has hidden or non-ASCII characters")
    return k.upper()


def _fields_value(value: str, where: str) -> None:
    items = [i.strip() for i in value.split(",")]
    if not 1 <= len(items) <= 60:
        raise GuardrailBlock(f"{where} FIELDS must list 1 to 60 fields")
    for item in items:
        m = QUOTED_FIELD.fullmatch(item)
        name = m.group(1) if m else None
        if not name or name.lower() in CORE_TARGETS or name in search_time.RESERVED:
            raise GuardrailBlock(f"{where} FIELDS entry {item[:80]!r} is not allowed")


def check(
    confs: dict[str, dict[str, dict[str, str]]],
    job: str,
    sourcetype: str,
    app: str | None = None,
    catalog=None,
) -> None:
    """Raise GuardrailBlock unless every file, stanza, key and value is allowed.

    app: the registered TA a promoted package belongs to, so a legacy add-on keeps its own
    stanza prefix; None (every test deploy) means the current prefix.
    catalog: the CIM definitions in use (tags allowed = the catalog's tags); default bundled."""
    try:
        require_sourcetype(sourcetype)  # never [default], [source::], [host::] (appsec H1)
    except ValueError as e:
        raise GuardrailBlock(str(e)) from None
    for conf in confs:
        if conf not in CONF_FILES:
            raise GuardrailBlock(f"{conf}.conf is not allowed in a Parsemaxxing add-on")
    try:
        prefix = stanza_prefix(job, app)
    except ValueError as e:
        raise GuardrailBlock(str(e)) from None
    own_transforms = set(confs.get("transforms", {}))

    for stanza, settings in confs.get("props", {}).items():
        # Only the job's own test sourcetype: no [default], [source::...], [host::...], [rule::].
        if stanza != sourcetype:
            raise GuardrailBlock(f"props stanza [{stanza}] is not this job's sourcetype")
        # Splunk keys are case-sensitive and the checks below fold case: two spellings of one
        # key, or an exact key in another case (which Splunk would ignore), fail closed.
        folded = [norm(k).upper() for k in settings]
        if len(set(folded)) != len(folded):
            raise GuardrailBlock(f"props [{stanza}] sets a key twice in different cases")
        for key in settings:
            if norm(key).upper() in PROPS_EXACT and key != norm(key).upper():
                raise GuardrailBlock(f"props key {key} must be written {norm(key).upper()}")
        linemerge_rule(settings)
        for key, value in settings.items():
            k = _key(key, f"props [{stanza}]")
            if FORBIDDEN.match(k):
                raise GuardrailBlock(f"props key {key} is forbidden")
            if k not in PROPS_EXACT and not k.startswith(PROPS_PREFIXES):
                raise GuardrailBlock(f"props key {key} is not on the allowlist")
            if k in INDEX_TIME:  # re-check the value's type and bounds, not just the key
                try:
                    INDEX_TIME[k](value)
                except GuardrailBlock as e:
                    raise GuardrailBlock(f"props {key} {e}") from None
            if k == "KV_MODE" and value not in search_time.KV_MODES:
                raise GuardrailBlock(f"KV_MODE {value!r} is not allowed")
            if k.startswith("REPORT-"):
                for name in (n.strip() for n in value.split(",")):
                    if name not in own_transforms or not name.startswith(prefix):
                        raise GuardrailBlock(
                            f"{key} references transform {name!r} outside this job"
                        )
            if k.startswith("EVAL-"):
                targets = [k.split("-", 1)[1]]
                refs = {r.lower() for r in search_time._references(value)}
                if refs & search_time.ENVIRONMENT or any(r.startswith("_") for r in refs):
                    raise GuardrailBlock(f"{key} depends on where or when it runs")
            elif k.startswith("FIELDALIAS-"):
                targets = ALIAS_TARGETS.findall(norm(value))
                if not targets:
                    raise GuardrailBlock(f"{key} has no AS target")
            else:
                targets = []
            for target in (t.lower() for t in targets):
                if target in CORE_TARGETS or target.startswith("_"):
                    raise GuardrailBlock(f"{key} may not write the core field {target}")

    for stanza, settings in confs.get("transforms", {}).items():
        if not stanza.startswith(prefix):
            raise GuardrailBlock(f"transform [{stanza}] must start with {prefix}")
        for key, value in settings.items():
            k = _key(key, f"transforms [{stanza}]")
            if k not in TRANSFORM_KEYS or key != k:  # case-sensitive in Splunk
                raise GuardrailBlock(f"transforms key {key} is not on the allowlist")
            if k == "DELIMS" and value not in DELIMS_VALUES:
                raise GuardrailBlock(f"transform [{stanza}] DELIMS {value[:40]!r} is not allowed")
            if k == "FIELDS":
                _fields_value(value, f"transform [{stanza}]")
            if k == "FORMAT" and FORMAT_BLOCK.search(value):
                raise GuardrailBlock(
                    f"transform [{stanza}] FORMAT may not write metadata or queues"
                )

    for stanza, settings in confs.get("eventtypes", {}).items():
        if not stanza.startswith(prefix):
            raise GuardrailBlock(f"eventtype [{stanza}] must start with {prefix}")
        if set(settings) - {"search"}:
            raise GuardrailBlock(f"eventtype [{stanza}] may only set search")
        search = settings.get("search", "")
        anchor = f"sourcetype={sourcetype}"
        if search != anchor:
            inner = search.removeprefix(f"{anchor} (").removesuffix(")")
            if (
                not search.startswith(f"{anchor} (")
                or not search.endswith(")")
                or not search_time._balanced(inner)
                or search_time.FILTER_BLOCK.search(inner)
            ):
                raise GuardrailBlock(f"eventtype [{stanza}] is not anchored on {anchor}")

    allowed_tags = (catalog or cim_spec.bundled()).allowed_tags()
    for stanza, settings in confs.get("tags", {}).items():
        name = stanza.removeprefix("eventtype=")
        if stanza == name or name not in confs.get("eventtypes", {}):
            raise GuardrailBlock(f"tags [{stanza}] must tag one of this job's eventtypes")
        for tag, value in settings.items():
            if tag not in allowed_tags or value != "enabled":
                raise GuardrailBlock(f"tag {tag}={value} is not allowed")
