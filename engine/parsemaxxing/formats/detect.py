"""Code detection signatures per log format (design 7.17): a hint for the Profiler, never a
decision. The Profiler gets the hint as data and its answer is cross-checked against it.

Only the start of the file is read (MAX_SCAN bytes, MAX_LINES lines). Encoding comes from a BOM
or from byte patterns; the raw bytes are never converted or rewritten.
"""

import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from parsemaxxing.formats.safe import UnsafeInput, parse_csv, parse_json

MAX_SCAN = 1024 * 1024
MAX_LINES = 500
FORMATS = (
    "json",
    "json_multiline",
    "kv",
    "syslog",
    "syslog_payload",
    "cef",
    "leef",
    "csv",
    "delimited",
    "w3c",
    "xml",
    "multiline_text",
    "fixed_width",
    "other",
)
SYSLOG = re.compile(
    r"(?:<\d{1,3}>)?(?:1 \d{4}-\d{2}-\d{2}T\S+ \S+ \S+ \S+ \S+ (?:-|\[.*?\])"  # RFC 5424
    r"|[A-Z][a-z]{2} [ \d]\d \d{2}:\d{2}:\d{2} \S+ [^:\s]{1,64}(?:\[\d+\])?:"  # RFC 3164
    r"|\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\S* \S+ [^:\s]{1,64}(?:\[\d+\])?:"  # ISO header
    r"|<\d{1,3}>)\s?"
)
CEF = re.compile(r"CEF:\d+\|")
LEEF = re.compile(r"LEEF:[12]\.0\|")
KV = re.compile(r"(?:^|[\s,;])[A-Za-z_][\w.-]{0,63}=(?:\"[^\"]*\"|[^\s,;]*)")
TIMESTAMP_START = re.compile(
    r"\s*(?:\[)?(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}|[A-Z][a-z]{2} [ \d]\d \d{2}:\d{2}:\d{2}"
    r"|\d{2}/[A-Z][a-z]{2}/\d{4}:\d{2}:\d{2}:\d{2}|\d{10}(?:\.\d+)?\b)"
)
XML_TAG = re.compile(r"<([A-Za-z_][\w.:-]{0,100})[\s>/]")
NAME = re.compile(r'"?[A-Za-z_][\w .()-]{0,63}"?')


@dataclass
class FormatHint:
    format: str
    payload_format: str | None = None
    encoding: str = "utf-8"
    header_lines: int = 0
    confidence: float = 0.0
    evidence: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def encoding_of(raw: bytes) -> tuple[str, int]:
    """(encoding, BOM length) from a BOM or byte patterns."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8", 3
    if raw.startswith(b"\xff\xfe"):
        return "utf-16le", 2
    if raw.startswith(b"\xfe\xff"):
        return "utf-16be", 2
    head = raw[:4096]
    if len(head) >= 4:
        even, odd = head[0::2].count(0), head[1::2].count(0)
        if odd > 0.4 * len(head) / 2 and even < 0.05 * len(head) / 2:
            return "utf-16le", 0
        if even > 0.4 * len(head) / 2 and odd < 0.05 * len(head) / 2:
            return "utf-16be", 0
    try:
        raw[:MAX_SCAN].decode("utf-8")
    except UnicodeDecodeError as e:
        if e.start < MAX_SCAN - 4:  # not just a character cut at the scan limit
            return "latin-1", 0
    return "utf-8", 0


def _share(lines: list[str], test) -> float:
    return sum(1 for ln in lines if test(ln)) / max(len(lines), 1)


def _json_obj(text: str) -> bool:
    try:
        return isinstance(parse_json(text, max_bytes=256 * 1024), dict)
    except UnsafeInput:
        return False


def _payload(rest: list[str]) -> tuple[str | None, float]:
    """The format inside a syslog message body, if one dominates."""
    for fmt, test in (
        ("cef", lambda s: bool(CEF.match(s))),
        ("leef", lambda s: bool(LEEF.match(s))),
        ("json", lambda s: s.startswith("{") and _json_obj(s)),
        ("kv", lambda s: len(KV.findall(s)) >= 3),
    ):
        share = _share(rest, test)
        if share >= 0.8:
            return fmt, share
    return None, 0.0


def _columns(lines: list[str], delim: str) -> tuple[bool, int]:
    """Do (nearly) all lines have the same column count? Quoted delimiters do not count."""
    try:
        rows = parse_csv("\n".join(lines), delimiter=delim)
    except UnsafeInput:
        return False, 0
    counts = Counter(len(r) for r in rows if r)
    if not counts:
        return False, 0
    n, hits = counts.most_common(1)[0]
    return n >= 2 and hits >= 0.9 * len(rows), n


def detect(raw: bytes) -> FormatHint:
    encoding, bom = encoding_of(raw)
    text = raw[bom : bom + MAX_SCAN].decode(encoding, errors="replace")
    all_lines = text.splitlines()[:MAX_LINES]
    lines = [ln for ln in all_lines if ln.strip()]
    hint = FormatHint("other", encoding=encoding)
    if encoding != "utf-8" or bom:
        hint.evidence.append(f"encoding {encoding}" + (" (byte order mark)" if bom else ""))
    if not lines:
        hint.evidence.append("no non-empty lines")
        return hint

    def done(fmt: str, confidence: float, why: str, **kw) -> FormatHint:
        hint.format, hint.confidence = fmt, round(confidence, 2)
        hint.evidence.append(why)
        for k, v in kw.items():
            setattr(hint, k, v)
        return hint

    first = lines[0].lstrip()
    # XML: a declaration, or most lines are elements with one repeated root.
    if first.startswith("<?xml") or (first.startswith("<") and not SYSLOG.match(first)):
        roots = Counter(m.group(1) for ln in lines if (m := XML_TAG.match(ln)))
        root, n = roots.most_common(1)[0] if roots else ("", 0)
        if first.startswith("<?xml") or n >= 2:
            return done("xml", 0.9, f"XML: <{root}> starts {n} lines" if n else "XML declaration")
    # W3C / IIS: #Fields: directive.
    directives = [ln for ln in lines if ln.startswith("#")]
    if any(ln.startswith("#Fields:") for ln in directives):
        return done(
            "w3c",
            0.95,
            "W3C #Fields: directive",
            header_lines=len(directives),
            payload_format=None,
        )
    share = _share(lines, lambda s: s.lstrip().startswith("{") and _json_obj(s))
    if share >= 0.8:
        return done("json", share, f"{share:.0%} of lines are JSON objects")
    if first.startswith(("{", "[")):
        starts = sum(1 for ln in all_lines if ln.startswith(("{", "[")))
        if starts and len(lines) > starts:
            return done("json_multiline", 0.7, f"{starts} objects spanning {len(lines)} lines")
    for fmt, pattern in (("cef", CEF), ("leef", LEEF)):
        share = _share(lines, lambda s, p=pattern: bool(p.match(s)))
        if share >= 0.8:
            return done(fmt, share, f"{share:.0%} of lines start with {fmt.upper()}:")
        share = _share(lines, lambda s, p=pattern: bool(p.search(s)))
        if share >= 0.8:  # behind a transport header (usually syslog)
            return done(
                "syslog_payload",
                share,
                f"{fmt.upper()} after a header on {share:.0%} of lines",
                payload_format=fmt,
            )
    share = _share(lines, lambda s: bool(SYSLOG.match(s)))
    if share >= 0.8:
        rest = [SYSLOG.sub("", ln, count=1) for ln in lines]
        rest = [re.sub(r"^[A-Za-z][\w./-]{0,63}(?:\[\d+\])?:\s", "", r) for r in rest]
        payload, pshare = _payload(rest)
        if payload:
            return done(
                "syslog_payload",
                min(share, pshare),
                f"syslog header on {share:.0%} of lines, {payload} payload",
                payload_format=payload,
            )
        return done("syslog", share, f"syslog header on {share:.0%} of lines")
    share = _share(lines, lambda s: len(KV.findall(s)) >= 3)
    if share >= 0.8:
        return done("kv", share, f"key=value pairs dominate {share:.0%} of lines")
    for delim, fmt in ((",", "csv"), ("\t", "delimited"), ("|", "delimited"), (";", "delimited")):
        ok, cols = _columns(lines, delim)
        if ok and (cols >= 3 or (delim == "," and cols >= 2)):
            header = all(NAME.fullmatch(c.strip()) for c in lines[0].split(delim))
            name = "tab" if delim == "\t" else delim
            repeats = sum(1 for ln in lines if ln.strip() == lines[0].strip()) if header else 0
            return done(
                fmt,
                0.8,
                f"{cols} columns separated by {name!r}" + (", header row" if header else ""),
                header_lines=repeats,
            )
    lengths = Counter(len(ln) for ln in lines)
    if len(lines) >= 3 and lengths.most_common(1)[0][1] == len(lines) and len(lines[0]) >= 20:
        if re.search(r"\S  +\S", lines[0]):
            return done("fixed_width", 0.7, f"every line is {len(lines[0])} characters")
    stamped = _share(lines, lambda s: bool(TIMESTAMP_START.match(s)))
    if TIMESTAMP_START.match(lines[0]) and 0.05 < 1 - stamped < 0.95:
        return done(
            "multiline_text",
            0.7,
            f"{1 - stamped:.0%} of lines continue a timestamped line",
        )
    hint.evidence.append("no format signature matched")
    return hint
