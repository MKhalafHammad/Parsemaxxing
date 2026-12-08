"""Engine-side parsing of untrusted log text with caps (design 7.17 "Engine-side parsing safety").

XML goes only through defusedxml: no DTD, no entity declarations, no external access, so an
XXE or entity-expansion document is refused instead of fetched or expanded. JSON depth is
checked on the text before json.loads sees it; JSON and CSV are size-capped.
"""

import csv
import io
import json

# Type only; every parse goes through defusedxml below.
from xml.etree.ElementTree import Element  # nosec B405

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError
from defusedxml.ElementTree import fromstring as _xml_fromstring

MAX_BYTES = 8 * 1024 * 1024
MAX_DEPTH = 64
MAX_CSV_ROWS = 100_000
MAX_CSV_FIELD = 64 * 1024


class UnsafeInput(ValueError):
    """Text the engine refuses to parse (too big, too deep, DTD or entities, malformed)."""


def _size(text: str, max_bytes: int) -> None:
    if len(text) > max_bytes or len(text.encode("utf-8", "surrogatepass")) > max_bytes:
        raise UnsafeInput(f"input larger than {max_bytes} bytes")


def parse_xml(text: str, max_bytes: int = MAX_BYTES) -> Element:
    """One XML document; DTDs, entity declarations and external references are refused."""
    _size(text, max_bytes)
    try:
        return _xml_fromstring(text, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except DefusedXmlException as e:
        raise UnsafeInput(f"XML refused: {type(e).__name__}") from None
    except (ParseError, ValueError) as e:
        raise UnsafeInput(f"not well-formed XML: {e}") from None


def json_depth(text: str) -> int:
    """Deepest bracket nesting outside strings (a scan, so no recursion on hostile input)."""
    depth = deepest = 0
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
        elif ch in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif ch in "]}":
            depth -= 1
    return deepest


def parse_json(text: str, max_depth: int = MAX_DEPTH, max_bytes: int = MAX_BYTES):
    _size(text, max_bytes)
    if json_depth(text) > max_depth:
        raise UnsafeInput(f"JSON nested deeper than {max_depth}")
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as e:
        raise UnsafeInput(f"not valid JSON: {e}") from None


def parse_csv(
    text: str,
    delimiter: str = ",",
    max_bytes: int = MAX_BYTES,
    max_rows: int = MAX_CSV_ROWS,
    max_field: int = MAX_CSV_FIELD,
) -> list[list[str]]:
    _size(text, max_bytes)
    rows = []
    old = csv.field_size_limit()
    csv.field_size_limit(max_field)
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            if len(rows) >= max_rows:
                raise UnsafeInput(f"more than {max_rows} CSV rows")
            rows.append(row)
    except csv.Error as e:
        raise UnsafeInput(f"CSV refused: {e}") from None
    finally:
        csv.field_size_limit(old)
    return rows
