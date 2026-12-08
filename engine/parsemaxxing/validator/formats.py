"""Per-format Validator rules (design 7.17), code only.

- Counting: header and directive lines are never events (CSV and delimited header rows, W3C
  `#` lines); XML counts root elements; multi-line JSON counts top-level objects. Until Q20
  decides, header lines are still indexed (no nullQueue), so the checks drop them by content.
- Values: a value is compared with the event after CEF/LEEF unescaping and XML entity
  decoding (through defusedxml), as well as with the raw text.
"""

import re

from parsemaxxing.formats.safe import UnsafeInput, parse_xml

HEADED = {"csv", "delimited"}
XML_DECL = re.compile(r"<\?xml[^>]{0,200}\?>")
CEF_ESCAPE = re.compile(r"\\([\\|=nr])")
CEF_CHARS = {"\\": "\\", "|": "|", "=": "=", "n": "\n", "r": "\r"}


def header_set(text: str, fmt: str | None, header_lines: int = 0) -> set[str]:
    """The header row of a CSV/delimited file (its first non-empty line). header_lines counts
    how often it occurs: a rotated writer repeats it mid-file, and every copy is a header."""
    if fmt not in HEADED or header_lines <= 0:
        return set()
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    return {first.strip()} if first.strip() else set()


def is_header(raw: str, fmt: str | None, headers: set[str]) -> bool:
    if fmt == "w3c":
        return raw.lstrip().startswith("#")
    return raw.strip() in headers


def _json_objects(text: str) -> int:
    """Top-level JSON objects in a stream of pretty-printed objects (scan, no recursion)."""
    depth = count = 0
    in_str = escaped = False
    for ch in text:
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                count += 1
            if depth < 0:
                raise UnsafeInput("unbalanced JSON")
    return count


def record_count(text: str, fmt: str | None, header_lines: int = 0) -> int | None:
    """Records in the file for formats with their own rule; None means the default rule
    (one per line, or one per record start for multi-line text). UnsafeInput if the file
    cannot be counted safely (a DTD, an entity, too large): the count check then fails."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if fmt in HEADED:
        headers = header_set(text, fmt, header_lines)
        return sum(1 for ln in lines if ln.strip() not in headers)
    if fmt == "w3c":
        return sum(1 for ln in lines if not ln.lstrip().startswith("#"))
    if fmt == "xml":
        body = XML_DECL.sub("", text)
        return len(list(parse_xml(f"<pmx_records>{body}</pmx_records>")))
    if fmt == "json_multiline":
        return _json_objects(text)
    return None


def unescape_cef(text: str) -> str:
    """CEF/LEEF escaping: backslash before a pipe, an equals sign or a backslash; \\n, \\r."""
    return CEF_ESCAPE.sub(lambda m: CEF_CHARS[m.group(1)], text)


def xml_text(raw: str) -> str | None:
    """Element texts and attribute values of one XML event, entities decoded; None if the event
    is not well-formed XML or declares a DTD or entities."""
    start = raw.find("<")
    if start < 0:
        return None
    try:
        root = parse_xml(XML_DECL.sub("", raw[start:]))
    except UnsafeInput:
        return None
    parts = []
    for el in root.iter():
        parts += list(el.attrib.values())
        parts += [t for t in (el.text, el.tail) if t and t.strip()]
    return "\n".join(p.strip() for p in parts)


def variants(raw: str, fmt: str | None, payload_format: str | None = None) -> list[str]:
    """The event as text to compare values against: raw first, then decoded forms."""
    out = [raw]
    kinds = {fmt, payload_format}
    if kinds & {"cef", "leef"}:
        out.append(unescape_cef(raw))
    if "xml" in kinds and (decoded := xml_text(raw)) is not None:
        out.append(decoded)
    return out
