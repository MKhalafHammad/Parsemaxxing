"""Spec key table (design 7.12 "Spec bundles", Phase 17c): a key the target Splunk version does
not have is blocked, a deprecated one is warned, no bundle means a visible "skipped" warning.
Every spec file here is written by cim_helpers in the spec layout; no Splunk spec is used."""

import tarfile

import pytest
from cim_helpers import MiB, _info, spec_bundle, spec_text, tgz

spec_keys = pytest.importorskip("parsemaxxing.guardrails.spec_keys")
SpecRefused = spec_keys.SpecRefused
KeyTable, ClassKey, parse_spec = spec_keys.KeyTable, spec_keys.ClassKey, spec_keys.parse_spec

ST = "acme:vpn__test_abcd1234_a1"


def table(drop=(), version="10.2.0"):
    bundle = spec_keys.read_bundle(spec_bundle(version, drop=drop))
    return spec_keys.KeyTable(bundle.version, bundle.keys)


def addon(**props_extra):
    """What a generated add-on writes, every key family included."""
    return {
        "props": {
            ST: {
                "SHOULD_LINEMERGE": "false",
                "LINE_BREAKER": "([\\r\\n]+)",
                "TIME_PREFIX": "^",
                "TIME_FORMAT": "%Y-%m-%dT%H:%M:%S%Z",
                "MAX_TIMESTAMP_LOOKAHEAD": "32",
                "TRUNCATE": "10000",
                "KV_MODE": "json",
                "CHARSET": "UTF-16LE",
                "EXTRACT-pmx_header": "^(?<host_name>\\S+)",
                "REPORT-parsemaxxing_delims": "parsemaxxing_abcd1234_delims",
                "FIELDALIAS-src": "src_ip AS src",
                "EVAL-action": 'if(result=="ok","success","failure")',
                **props_extra,
            }
        },
        "transforms": {"parsemaxxing_abcd1234_delims": {"DELIMS": '"\\t"', "FIELDS": '"a","b"'}},
        "eventtypes": {"parsemaxxing_abcd1234_auth": {"search": f"sourcetype={ST}"}},
        "tags": {"eventtype=parsemaxxing_abcd1234_auth": {"authentication": "enabled"}},
    }


# --- parser -------------------------------------------------------------------------------------


def test_parse_spec_reads_keys_types_defaults_and_deprecation():
    keys = {k.key: k for k in spec_keys.parse_spec(spec_text("props"), "props", "10.2.0")}
    assert keys["SHOULD_LINEMERGE"].type == "<boolean>"
    assert keys["SHOULD_LINEMERGE"].default_value == "true"
    assert keys["KV_MODE"].default_value == "auto"
    assert keys["MUST_NOT_BREAK_AFTER"].deprecated is True
    assert keys["MUST_BREAK_AFTER"].deprecated is False
    assert keys["SHOULD_LINEMERGE"].stanza == "<spec>"
    assert all(k.file == "props" and k.version == "10.2.0" for k in keys.values())
    extract = keys["EXTRACT-<class>"]
    assert extract.pattern is not None
    assert extract.pattern.fullmatch("EXTRACT-pmx_header")
    assert not extract.pattern.fullmatch("EXTRACT-")
    assert keys["EVAL-<fieldname>"].pattern.fullmatch("EVAL-action")


def test_parse_spec_caps():
    with pytest.raises(SpecRefused):
        spec_keys.parse_spec("A = <x>\n" * (4 * MiB // 8 + 1), "props", "10.2.0")
    many = "".join(f"KEY_{i} = <string>\n" for i in range(50_001))
    with pytest.raises(SpecRefused):
        spec_keys.parse_spec(many, "props", "10.2.0")


def test_indented_or_commented_lines_are_not_keys():
    text = "[s]\n# HIDDEN = <x>\n  INDENTED = <x>\n* STAR = <x>\nREAL = <x>\n"
    assert [k.key for k in spec_keys.parse_spec(text, "props", "10.2.0")] == ["REAL"]


# --- the key check ------------------------------------------------------------------------------


def test_a_generated_addon_passes_against_its_version():
    blocked, warnings = spec_keys.check_keys(addon(), table())
    assert blocked == [] and warnings == []


@pytest.mark.parametrize("key", ["CHARSET", "BREAK_ONLY_BEFORE", "KV_MODE", "TIME_PREFIX"])
def test_a_key_missing_from_the_target_version_is_blocked(key):
    confs = addon(BREAK_ONLY_BEFORE="^\\d{4}")
    blocked, _ = spec_keys.check_keys(confs, table(drop=(key,), version="10.4.0"))
    assert len(blocked) == 1
    assert key in blocked[0] and "10.4.0" in blocked[0]


def test_a_transforms_key_missing_from_the_target_version_is_blocked():
    blocked, _ = spec_keys.check_keys(addon(), table(drop=("DELIMS",)))
    assert any("DELIMS" in b and "transforms" in b for b in blocked)


def test_a_deprecated_key_is_a_warning_not_a_block():
    blocked, warnings = spec_keys.check_keys(addon(MUST_NOT_BREAK_AFTER="x"), table())
    assert blocked == []
    assert len(warnings) == 1 and "MUST_NOT_BREAK_AFTER" in warnings[0]


def test_no_bundle_is_a_visible_skip_never_a_silent_pass():
    blocked, warnings = spec_keys.check_keys(addon(), None, "10.6.0")
    assert blocked == []
    assert warnings == ["key check skipped: no spec bundle for Splunk 10.6.0"]


@pytest.mark.parametrize(
    "key",
    [
        "EXTRACT-",  # an empty class
        "EXTRACTX-a",
        "XEXTRACT-a",
        "kv_mode",  # keys are case-sensitive in the spec
        "KV_MODE ",
        "CHARSET​",
        "SEDCMD",  # the class key without its class
        "TOTALLY_MADE_UP",
        "<class>",
    ],
)
def test_lookalike_and_unknown_keys_are_blocked(key):
    blocked, _ = spec_keys.check_keys(addon(**{key: "x"}), table())
    assert any(key in b for b in blocked), blocked


def test_a_placeholder_only_props_key_does_not_allow_everything():
    """`<anything> = <string>` in a spec must not turn every props key into a valid one."""
    text = spec_text("props") + "\n[<other>]\n<anything> = <string>\n"
    keys = spec_keys.parse_spec(text, "props", "10.2.0")
    tbl = spec_keys.KeyTable("10.2.0", keys)
    assert tbl.lookup("props", "TOTALLY_MADE_UP") is None
    assert tbl.lookup("tags", "authentication") is None  # no tags spec in this table


def test_tag_names_match_the_tags_spec_placeholder():
    assert table().lookup("tags", "authentication") is not None


def test_a_key_in_the_wrong_file_is_blocked():
    confs = {"transforms": {"parsemaxxing_abcd1234_x": {"KV_MODE": "json"}}}
    blocked, _ = spec_keys.check_keys(confs, table())
    assert blocked and "KV_MODE" in blocked[0]


# --- bundles ------------------------------------------------------------------------------------


def test_read_bundle_reads_version_and_every_spec_file():
    bundle = spec_keys.read_bundle(spec_bundle("10.6.1"))
    assert bundle.version == "10.6.1"
    assert {k.file for k in bundle.keys} == {"props", "transforms", "eventtypes", "tags"}
    assert len(bundle.sha256) == 64


def test_default_props_fills_missing_defaults():
    body = b"[default]\nTRUNCATE = 10000\nCHARSET = UTF-8\nMAX_EVENTS = 256\n"
    extra = [(_info("system/default/props.conf", body), body)]
    bundle = spec_keys.read_bundle(spec_bundle(extra=extra))
    keys = {k.key: k for k in bundle.keys if k.file == "props"}
    assert keys["MAX_EVENTS"].default_value == "256"
    assert keys["CHARSET"].default_value == "ASCII"  # the spec's own Default: wins


@pytest.mark.parametrize("version", ["9.4.2", "8.2.0", "10.1.9"])
def test_bundle_for_an_unsupported_splunk_version_is_refused(version):
    with pytest.raises(SpecRefused):
        spec_keys.read_bundle(spec_bundle(version))


def _bundle_with(extra):
    return spec_bundle(extra=extra)


def _link(name, kind):
    ti = _info(name, kind=kind)
    ti.linkname = "/etc/passwd"
    return ti, b""


@pytest.mark.parametrize(
    "data",
    [
        _bundle_with([(_info("system/README/../../x.conf.spec", b"A = <x>\n"), b"A = <x>\n")]),
        _bundle_with([(_info("/etc/x.conf.spec", b"A = <x>\n"), b"A = <x>\n")]),
        _bundle_with([_link("system/README/inputs.conf.spec", tarfile.SYMTYPE)]),
        _bundle_with([_link("system/README/outputs.conf.spec", tarfile.LNKTYPE)]),
        _bundle_with([(_info("system/README/dev", kind=tarfile.CHRTYPE), b"")]),
        _bundle_with([(_info("system/README/big.conf.spec", b"#" * (8 * MiB + 1)),
                       b"#" * (8 * MiB + 1))]),
        _bundle_with([(_info("system/README/huge.conf.spec", b"#" * (5 * MiB)),
                       b"#" * (5 * MiB))]),
        _bundle_with([(_info("system/README/latin.conf.spec", b"K = <\xe9>\n"),
                       b"K = <\xe9>\n")]),
        tgz([(_info("system/README/props.conf.spec", b"A = <x>\n"), b"A = <x>\n")]),
        tgz([(_info("splunk.version", b"VERSION=10.2.0\n"), b"VERSION=10.2.0\n")]),
        tgz([(_info("splunk.version", b"VERSION=10.2.0; rm\n"), b"VERSION=10.2.0; rm\n")]),
        b"not a tar at all",
    ],
    ids=["traversal", "absolute", "symlink", "hardlink", "device", "oversized_member",
         "spec_over_4mib", "not_utf8", "no_version_file", "no_spec_files", "bad_version",
         "garbage"],
)  # fmt: skip
def test_hostile_or_broken_bundles_are_refused(data, monkeypatch):
    monkeypatch.setattr(tarfile.TarFile, "extractall", lambda *a, **k: pytest.fail("extracted"))
    with pytest.raises(SpecRefused):
        spec_keys.read_bundle(data)


def test_many_placeholders_cannot_hang_the_lookup():
    """P17c-L1: a hostile spec key with many placeholders once took minutes per lookup."""
    import time

    key = "-".join(f"<a{i}>" for i in range(12))
    t = KeyTable("10.2.0", parse_spec(f"[x]\nE{key}Z = <string>\n", "props", "10.2.0"))
    start = time.monotonic()
    assert t.lookup("props", "E" + "-" * 60 + "!") is None
    assert t.lookup("props", "E" + "-".join("v" * 12) + "Z") is not None
    assert time.monotonic() - start < 1


@pytest.mark.parametrize("seed", range(20))
def test_class_key_matching_agrees_with_the_regex(seed):
    import random
    import re

    rng = random.Random(seed)  # noqa: S311 - reproducible test inputs, not security
    for _ in range(200):
        parts = ["".join(rng.choice("ab-") for _ in range(rng.randint(0, 3)))]
        for _ in range(rng.randint(1, 3)):
            parts.append("".join(rng.choice("ab-") for _ in range(rng.randint(0, 3))))
        key = "".join(rng.choice("ab-") for _ in range(rng.randint(0, 10)))
        want = bool(re.fullmatch(".+".join(re.escape(p) for p in parts), key))
        assert ClassKey(parts).fullmatch(key) is want, (parts, key)
