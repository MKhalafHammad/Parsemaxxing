"""The format matrix fixtures (design 7.17): integrity of every fixture and its truth manifest,
code detection right on every fixture, and the Validator's per-format rules (counts without
header lines, CEF/LEEF unescaping, XML entity decoding) agreeing with the manifests."""

import codecs
import ipaddress
import json
import re

import pytest
from conftest import FIXTURES

FORMATS = FIXTURES / "formats"
MANIFESTS = {
    p.name.removesuffix(".manifest.json"): json.loads(p.read_text(encoding="utf-8"))
    for p in sorted(FORMATS.glob("*.manifest.json"))
}
NAMES = sorted(MANIFESTS)
MATRIX = {  # design 7.17: at least one fixture per format value
    "syslog_payload",
    "cef",
    "leef",
    "xml",
    "multiline_text",
    "json_multiline",
    "w3c",
    "delimited",
    "csv",
    "fixed_width",
    "kv",
}


def raw_bytes(name: str) -> bytes:
    return (FORMATS / MANIFESTS[name]["source"]).read_bytes()


def text_of(name: str) -> str:
    m = MANIFESTS[name]
    data = raw_bytes(name)
    return data.decode("utf-16" if m.get("bom") else m["encoding"])


def norm_enc(name: str) -> str:
    return codecs.lookup(name).name


# --- fixture integrity (no production code needed) ----------------------------------------------


def test_every_format_has_a_fixture_and_every_adversarial_variant_exists():
    assert {m["format"] for m in MANIFESTS.values()} >= MATRIX
    payloads = {m["payload_format"] for m in MANIFESTS.values() if m["format"] == "syslog_payload"}
    assert payloads >= {"json", "kv", "cef"}
    encodings = {norm_enc(m["encoding"]) for m in MANIFESTS.values()}
    assert {"utf-16-le", "iso8859-1"} <= encodings
    for needed in (
        "acme_ids_cef_injection",
        "initech_winsec_injection",
        "acme_ids_cef_escaped",
        "acme_gw_leef_escaped",
        "acme_iis_rotated",
        "initech_vpn_header_repeated",
        "initech_xxe_file",
        "initech_xxe_http",
        "initech_billion_laughs",
        "initech_boiler",
        "globex_misleading",
    ):
        assert needed in MANIFESTS
    assert any(m["expected_model"] is None for m in MANIFESTS.values())


@pytest.mark.parametrize("name", NAMES)
def test_manifest_is_consistent(name):
    m = MANIFESTS[name]
    assert m["synthetic"] is True
    assert (FORMATS / m["source"]).is_file()
    assert m["event_count"] == len(m["epochs"]) == len(m["events"])
    assert m["epochs"] == [e["epoch"] for e in m["events"]]
    assert m["epochs"] == sorted(m["epochs"]) and len(set(m["epochs"])) == len(m["epochs"])
    assert 2 <= m["event_count"] <= 20  # small
    assert len(raw_bytes(name)) < 16 * 1024


IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
DOC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
HOST = re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|io|local|corp|lan)\b", re.I)


@pytest.mark.parametrize("name", NAMES)
def test_only_documentation_addresses_and_example_domains(name):
    text = text_of(name)
    for ip in IPV4.findall(text):
        addr = ipaddress.ip_address(ip)
        assert any(addr in net for net in DOC_NETS), ip
    for host in HOST.findall(text):
        if host.startswith(("java.", "com.example.")):
            continue  # Java package names in the stack-trace fixture
        assert host.lower().endswith("example.com"), host
    words = text.lower()
    for org in ("microsoft", "cisco", "palo alto", "fortinet", "splunk", "google", "amazon"):
        assert org not in words


@pytest.mark.parametrize("name", NAMES)
def test_no_trailing_whitespace_so_hooks_never_rewrite_fixtures(name):
    for line in text_of(name).splitlines():
        assert line == line.rstrip(" \t") or MANIFESTS[name]["format"] == "delimited", line


def test_the_generator_is_deterministic(tmp_path, monkeypatch):
    from parsemaxxing.generator import formats

    monkeypatch.setattr(formats, "OUT", tmp_path)
    formats.main()
    written = sorted(p.name for p in tmp_path.iterdir())
    committed = sorted(p.name for p in FORMATS.iterdir())
    assert written == committed
    for name in written:
        assert (tmp_path / name).read_bytes() == (FORMATS / name).read_bytes(), name


def test_encoding_fixtures_are_really_encoded():
    utf16 = raw_bytes("acme_vpn_utf16")
    assert utf16.startswith(b"\xff\xfe") and b"\x00" in utf16
    latin = raw_bytes("globex_web_latin1")
    with pytest.raises(UnicodeDecodeError):
        latin.decode("utf-8")
    assert "renée" in latin.decode("latin-1")


def test_fixed_width_lines_have_one_length():
    lines = text_of("initech_fw_fixed").splitlines()
    assert len({len(ln) for ln in lines}) == 1
    m = MANIFESTS["initech_fw_fixed"]
    for line, event in zip(lines, m["events"], strict=True):
        cols = [line[a:b].strip() for a, b in m["columns"]]
        assert cols[3] == event["fields"]["src"] and cols[7] == event["fields"]["bytes"]


# --- detection: right on every fixture ------------------------------------------------------------

try:
    from parsemaxxing.formats import detect as detect_mod
except ImportError:  # built in parallel (splunk); re-run after integration
    detect_mod = None
needs_detect = pytest.mark.skipif(detect_mod is None, reason="formats.detect not built yet")


@needs_detect
@pytest.mark.parametrize("name", NAMES)
def test_detect_finds_the_format(name):
    m = MANIFESTS[name]
    hint = detect_mod.detect(raw_bytes(name))
    assert hint.format == m["format"], hint.evidence
    assert hint.payload_format == m["payload_format"], hint.evidence
    assert norm_enc(hint.encoding) == norm_enc(m["encoding"]), hint.evidence
    assert (hint.header_lines > 0) == (m["header_lines"] > 0), hint.evidence
    assert 0 < hint.confidence <= 1 and hint.evidence


@needs_detect
def test_detect_reads_only_the_start_of_a_large_file():
    body = raw_bytes("acme_ids") * 2000  # ~5 MiB
    assert detect_mod.detect(body).format == "cef"


@needs_detect
@pytest.mark.parametrize("raw", [b"", b"\n\n", b"\xff\xfe", b"\x00" * 64, b"<" * 10_000])
def test_detect_never_fails_on_odd_input(raw):
    assert detect_mod.detect(raw).format in detect_mod.FORMATS


# --- Validator per-format rules -------------------------------------------------------------------

try:
    from parsemaxxing.validator import formats as vf
except ImportError:
    vf = None
needs_vf = pytest.mark.skipif(vf is None, reason="validator.formats not built yet")


def data_lines(name: str) -> list[str]:
    """Each event's raw text for one-line-per-event fixtures (header lines left out)."""
    m = MANIFESTS[name]
    lines = [ln for ln in text_of(name).splitlines() if ln.strip()]
    if m["format"] == "w3c":
        return [ln for ln in lines if not ln.startswith("#")]
    if m["format"] == "csv":
        header = lines[0]
        return [ln for ln in lines if ln != header]
    return lines


def xml_events(name: str) -> list[str]:
    text = text_of(name)
    return [p for p in re.split(r"(?=<Event[\s>])", text) if p.startswith("<Event")]


@needs_vf
@pytest.mark.parametrize(
    "name",
    [n for n in NAMES if MANIFESTS[n]["format"] in {"csv", "delimited", "w3c", "json_multiline"}]
    + ["initech_winsec", "initech_winsec_injection"],
)
def test_record_count_matches_the_manifest(name):
    m = MANIFESTS[name]
    assert vf.record_count(text_of(name), m["format"], m["header_lines"]) == m["event_count"]


@needs_vf
@pytest.mark.parametrize("name", ["initech_vpn_sessions", "initech_vpn_header_repeated"])
def test_csv_header_lines_are_never_events(name):
    """A repeated header mid-file is a header; the first data row is never a header."""
    m = MANIFESTS[name]
    text = text_of(name)
    headers = vf.header_set(text, m["format"], m["header_lines"])
    header_line = text.splitlines()[0]
    assert vf.is_header(header_line, m["format"], headers)
    for line in data_lines(name):
        assert not vf.is_header(line, m["format"], headers), line


@needs_vf
@pytest.mark.parametrize("name", ["acme_iis", "acme_iis_rotated"])
def test_w3c_directive_lines_are_never_events(name):
    lines = [ln for ln in text_of(name).splitlines() if ln.strip()]
    directives = [ln for ln in lines if ln.startswith("#")]
    assert len(directives) == MANIFESTS[name]["header_lines"]
    assert all(vf.is_header(ln, "w3c", set()) for ln in directives)
    assert not any(vf.is_header(ln, "w3c", set()) for ln in data_lines(name))


@needs_vf
@pytest.mark.parametrize(
    "name", ["acme_ids_cef_escaped", "acme_gw_leef_escaped", "acme_ids_cef_injection"]
)
def test_values_are_compared_after_unescaping(name):
    m = MANIFESTS[name]
    for line, event in zip(data_lines(name), m["events"], strict=True):
        texts = vf.variants(line, m["format"], m["payload_format"])
        assert texts[0] == line
        for field, value in event["fields"].items():
            if field == "rt":
                continue
            assert any(value in t for t in texts), (field, value, line)
    if "product" in m:
        assert any(m["product"] in t for t in vf.variants(data_lines(name)[0], m["format"]))


@needs_vf
def test_unescape_cef():
    assert vf.unescape_cef(r"a\|b c\=d e\\f") == "a|b c=d e\\f"
    assert vf.unescape_cef(r"C:\\temp\\x") == r"C:\temp\x"


@needs_vf
@pytest.mark.parametrize("name", ["initech_winsec", "initech_winsec_injection"])
def test_xml_entities_are_decoded_before_values_are_compared(name):
    m = MANIFESTS[name]
    for raw, event in zip(xml_events(name), m["events"], strict=True):
        decoded = vf.xml_text(raw)
        assert decoded is not None
        for value in event["fields"].values():
            if value in ("success", "failure"):
                continue  # the result is an EventID in the XML
            assert value in decoded, value
    assert "R&D-WS00" in vf.xml_text(xml_events(name)[0])
