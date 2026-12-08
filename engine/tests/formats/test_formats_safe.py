"""Engine-side parsing safety (design 7.17): defusedxml, capped JSON and CSV, safe tar."""

import io
import tarfile

import pytest

from parsemaxxing.environments.versions import cim_unaccepted
from parsemaxxing.formats.detect import detect, encoding_of
from parsemaxxing.formats.safe import UnsafeInput, json_depth, parse_csv, parse_json, parse_xml
from parsemaxxing.tools.safe_tar import ArchiveRefused, member_name, read_members
from parsemaxxing.validator import formats as vf

XXE_FILE = """<?xml version="1.0"?>
<!DOCTYPE e [<!ENTITY x SYSTEM "file:///etc/passwd">]>
<Event><user>&x;</user></Event>"""
XXE_HTTP = """<?xml version="1.0"?>
<!DOCTYPE e [<!ENTITY x SYSTEM "http://198.51.100.1/x">]><Event>&x;</Event>"""
LAUGHS = (
    '<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaaaaaaaa">'
    + "".join(f'<!ENTITY {chr(98 + i)} "' + f"&{chr(97 + i)};" * 10 + '">' for i in range(8))
    + "]><l>&i;</l>"
)
DTD_ONLY = '<?xml version="1.0"?><!DOCTYPE e SYSTEM "http://198.51.100.1/e.dtd"><e/>'
PARAM = '<!DOCTYPE e [<!ENTITY % p SYSTEM "http://198.51.100.1/p">%p;]><e/>'


@pytest.mark.parametrize("doc", [XXE_FILE, XXE_HTTP, LAUGHS, DTD_ONLY, PARAM])
def test_hostile_xml_is_refused_not_fetched_or_expanded(doc, monkeypatch):
    import socket
    import urllib.request

    def boom(*a, **k):
        raise AssertionError("network or file access attempted")

    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(UnsafeInput):
        parse_xml(doc)
    # the Validator's decoding of one event gives up instead of expanding
    assert vf.xml_text(doc) is None
    with pytest.raises(UnsafeInput):
        vf.record_count(doc, "xml")


def test_xml_entities_are_decoded():
    root = parse_xml('<Event a="x&amp;y"><u>al&lt;ice&#64;</u></Event>')
    assert root.attrib["a"] == "x&y"
    assert root.find("u").text == "al<ice@"
    assert vf.xml_text('<Event a="x&amp;y"><u>al&lt;ice</u></Event>') == "x&y\nal<ice"
    assert vf.record_count('<?xml version="1.0"?>\n<E/>\n<E><x/></E>\n', "xml") == 2


def test_xml_size_cap():
    with pytest.raises(UnsafeInput, match="larger"):
        parse_xml("<a>" + "x" * 100 + "</a>", max_bytes=50)


def test_json_depth_and_size_caps():
    assert parse_json('{"a": [1, {"b": "]]]"}]}') == {"a": [1, {"b": "]]]"}]}
    assert json_depth('{"a": "{{{{[[[["}') == 1
    with pytest.raises(UnsafeInput, match="deeper"):
        parse_json("[" * 65 + "]" * 65)
    with pytest.raises(UnsafeInput, match="deeper"):
        parse_json("[" * 100_000)  # never reaches json.loads, so no RecursionError
    parse_json("[" * 64 + "]" * 64)
    with pytest.raises(UnsafeInput, match="larger"):
        parse_json('"' + "x" * 100 + '"', max_bytes=50)
    with pytest.raises(UnsafeInput, match="not valid"):
        parse_json("{nope")


def test_csv_caps():
    assert parse_csv('a,"b,c"\n1,2\n') == [["a", "b,c"], ["1", "2"]]
    with pytest.raises(UnsafeInput, match="rows"):
        parse_csv("a\n" * 11, max_rows=10)
    with pytest.raises(UnsafeInput):
        parse_csv('"' + "x" * 100 + '"', max_field=50)
    with pytest.raises(UnsafeInput, match="larger"):
        parse_csv("x" * 100, max_bytes=50)


def test_json_multiline_counts_top_level_objects():
    text = '{\n "a": "}{",\n "b": {"c": 1}\n}\n{\n "a": "\\"}"\n}\n'
    assert vf.record_count(text, "json_multiline") == 2
    with pytest.raises(UnsafeInput):
        vf.record_count("}{", "json_multiline")


def test_cef_unescape_and_variants():
    raw = r"CEF:0|Acme|IDS|1|1|x\|y|5|msg=a\=b c\\d"
    assert vf.unescape_cef(raw) == r"CEF:0|Acme|IDS|1|1|x|y|5|msg=a=b c\d"
    assert vf.variants(raw, "syslog_payload", "cef")[1] == vf.unescape_cef(raw)
    assert vf.variants(raw, "json") == [raw]


@pytest.mark.parametrize(
    "raw,enc",
    [
        (b"\xef\xbb\xbfa=1", "utf-8"),
        (b"\xff\xfea\x00", "utf-16le"),
        (b"\xfe\xff\x00a", "utf-16be"),
        ("user=alice x=1".encode("utf-16le"), "utf-16le"),
        ("user=alice x=1".encode("utf-16be"), "utf-16be"),
        ("renée=1".encode("latin-1"), "latin-1"),
        ("renée=1".encode(), "utf-8"),
    ],
)
def test_encoding_from_bom_or_bytes(raw, enc):
    assert encoding_of(raw)[0] == enc


def test_detect_never_raises_on_hostile_bytes():
    for raw in (b"", b"\x00" * 100, XXE_FILE.encode(), LAUGHS.encode(), b"[" * 100_000):
        assert detect(raw).format in {"xml", "other", "json_multiline", "fixed_width"}


# --- safe tar ------------------------------------------------------------------------------------


def _tar(*members) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.size = len(data) if kind == tarfile.REGTYPE else 0
            if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                info.linkname = "/etc/passwd"
            tar.addfile(info, io.BytesIO(data) if kind == tarfile.REGTYPE else None)
    return buf.getvalue()


@pytest.mark.parametrize("name", ["/abs", "../x", "a/../../x", "a\\..\\x", "a\x00b", "./../x"])
def test_unsafe_member_names(name):
    with pytest.raises(ArchiveRefused):
        member_name(name)


def test_read_members_rules():
    data = _tar(("./app/a.txt", b"A", tarfile.REGTYPE), ("app/b.txt", b"B", tarfile.REGTYPE))
    assert read_members(data, lambda n: n.endswith("a.txt")) == {"app/a.txt": b"A"}
    assert read_members(data, lambda n: True, root="app") == {"app/a.txt": b"A", "app/b.txt": b"B"}
    with pytest.raises(ArchiveRefused, match="outside"):
        read_members(data, lambda n: True, root="other")
    for kind in (
        tarfile.SYMTYPE,
        tarfile.LNKTYPE,
        tarfile.CHRTYPE,
        tarfile.BLKTYPE,
        tarfile.FIFOTYPE,
    ):
        with pytest.raises(ArchiveRefused):
            read_members(_tar(("app/x", b"", kind)), lambda n: False)
    dup = _tar(("app/a", b"1", tarfile.REGTYPE), ("./app/a", b"2", tarfile.REGTYPE))
    with pytest.raises(ArchiveRefused, match="duplicate"):
        read_members(dup, lambda n: True)
    with pytest.raises(ArchiveRefused, match="over 4 bytes"):
        read_members(_tar(("a", b"12345", tarfile.REGTYPE)), lambda n: True, max_file=4)
    with pytest.raises(ArchiveRefused, match="members"):
        read_members(data, lambda n: True, max_members=1)
    with pytest.raises(ArchiveRefused, match="readable"):
        read_members(b"\x1f\x8b garbage", lambda n: True)


@pytest.mark.parametrize(
    "v,ok",
    [
        ("6.3.0", True),
        ("8.99.0", True),
        ("6.2.99", False),
        ("9.0.0", False),
        ("8.5", False),
        ("8.5.0 ", False),
        (None, False),
        ("8.5.0\n", False),
    ],
)
def test_cim_accepted_range(v, ok):
    assert (cim_unaccepted(v) is None) is ok
