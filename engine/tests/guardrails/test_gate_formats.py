"""Adversarial tests for the format keys (design 7.17): CHARSET, BREAK_ONLY_BEFORE,
MUST_BREAK_AFTER, KV_MODE values, DELIMS/FIELDS in transforms, and tags from the catalog."""

import pytest

from parsemaxxing.cim_spec.catalog import Catalog
from parsemaxxing.cim_spec.library import normalize_model
from parsemaxxing.guardrails import conf_gate
from parsemaxxing.guardrails.index_time import GuardrailBlock, gate
from tests.cim_spec.cim_builders import model_json

ST = "acme:fw__test_abcd1234_a1"
JOB = "abcd1234"
T = f"parsemaxxing_{JOB}_delims"
BASE = {"SHOULD_LINEMERGE": "false", "LINE_BREAKER": "([\\r\\n]+)", "TIME_FORMAT": "%s"}


def confs(props=None, transforms=None, eventtypes=None, tags=None) -> dict:
    out = {"props": {ST: props or {}}}
    if transforms is not None:
        out["transforms"] = transforms
    if eventtypes is not None:
        out["eventtypes"] = eventtypes
    if tags is not None:
        out["tags"] = tags
    return out


@pytest.mark.parametrize(
    "cs", ["UTF-8", "UTF-16LE", "UTF-16BE", "ISO-8859-1", "latin-1", "windows-1252", "AUTO"]
)
def test_listed_charsets_pass(cs):
    gate(BASE | {"CHARSET": cs})
    conf_gate.check(confs({"CHARSET": cs}), JOB, ST)


@pytest.mark.parametrize(
    "cs",
    [
        "utf-8",
        "UTF-8 ",
        " UTF-8",
        "UTF-7",
        "UTF8",
        "auto",
        "../../etc/passwd",
        "",
        "UTF-８",  # noqa: RUF001 - a lookalike on purpose
        "UTF-8​",
        "UTF-8,UTF-16LE",
        "EBCDIC-US",
    ],
)
def test_other_charsets_are_blocked(cs):
    with pytest.raises(GuardrailBlock, match="CHARSET"):
        gate(BASE | {"CHARSET": cs})
    with pytest.raises(GuardrailBlock):
        conf_gate.check(confs({"CHARSET": cs}), JOB, ST)


@pytest.mark.parametrize("key", ["BREAK_ONLY_BEFORE", "MUST_BREAK_AFTER"])
def test_merge_keys_need_should_linemerge_true(key):
    good = BASE | {"SHOULD_LINEMERGE": "true", key: r"^\d{4}-\d{2}-\d{2}"}
    gate(good)
    conf_gate.check(confs(good), JOB, ST)
    for merge in ("false", "True", "TRUE", "1", "yes"):
        bad = BASE | {"SHOULD_LINEMERGE": merge, key: r"^\d{4}"}
        with pytest.raises(GuardrailBlock):
            gate(bad)
        with pytest.raises(GuardrailBlock):
            conf_gate.check(confs(bad), JOB, ST)
    # props alone (no SHOULD_LINEMERGE at all) never passes the final gate
    with pytest.raises(GuardrailBlock, match="SHOULD_LINEMERGE"):
        conf_gate.check(confs({key: r"^\d{4}"}), JOB, ST)
    # a lower-case or lookalike spelling is refused, not ignored
    with pytest.raises(GuardrailBlock):
        conf_gate.check(confs({key.lower(): r"^\d{4}", "SHOULD_LINEMERGE": "false"}), JOB, ST)


@pytest.mark.parametrize("key", ["BREAK_ONLY_BEFORE", "MUST_BREAK_AFTER"])
@pytest.mark.parametrize(
    "value",
    ["", "(", "[", "a" * 201, "(a+)+$", "(a|aa)+$", "(x+x+)+y", "(\\w+\\s?)*$"],
)
def test_merge_key_regexes_are_typed_bounded_and_backtracking_safe(key, value):
    with pytest.raises(GuardrailBlock, match=key):
        gate(BASE | {"SHOULD_LINEMERGE": "true", key: value})


@pytest.mark.parametrize("mode", ["json", "xml", "auto", "none"])
def test_kv_mode_values(mode):
    conf_gate.check(confs({"KV_MODE": mode}), JOB, ST)


@pytest.mark.parametrize(
    "mode", ["XML", "Json", "multi", "auto_escaped", "multi:acme", "xml ", "", "x\u0000ml"]
)
def test_other_kv_modes_are_blocked(mode):
    with pytest.raises(GuardrailBlock, match="KV_MODE"):
        conf_gate.check(confs({"KV_MODE": mode}), JOB, ST)


def _report(delims='","', fields='"a", "b"'):
    return confs(
        {"REPORT-parsemaxxing_delims": T},
        {T: {"DELIMS": delims, "FIELDS": fields}},
    )


@pytest.mark.parametrize("d", ['","', '"\\t"', '"|"', '";"', '" "'])
def test_listed_delimiters_pass(d):
    conf_gate.check(_report(delims=d), JOB, ST)


@pytest.mark.parametrize(
    "d",
    ['",,"', '"=",":"', ",", '"\\n"', '"\\r"', '"a"', '""', '"," ', '"\\""', '"," , "="'],
)
def test_other_delims_are_blocked(d):
    with pytest.raises(GuardrailBlock, match="DELIMS"):
        conf_gate.check(_report(delims=d), JOB, ST)


@pytest.mark.parametrize(
    "fields",
    [
        '"_raw"',
        '"index", "a"',
        '"sourcetype"',
        '"_time"',
        '"pmx_raw"',
        "a, b",  # unquoted
        '"a b"',
        '"a"; "b"',
        '"a",, "b"',
        '"1abc"',
        '"' + "a" * 65 + '"',
        ", ".join(f'"f{i}"' for i in range(61)),
        '"a\\"b"',
        "",
    ],
)
def test_bad_fields_are_blocked(fields):
    with pytest.raises(GuardrailBlock, match="FIELDS"):
        conf_gate.check(_report(fields=fields), JOB, ST)


def test_report_still_cannot_point_outside_the_job():
    c = _report()
    c["props"][ST]["REPORT-parsemaxxing_delims"] = "someone_elses_transform"
    with pytest.raises(GuardrailBlock, match="outside this job"):
        conf_gate.check(c, JOB, ST)


def test_other_transform_keys_stay_forbidden():
    for key in ("REGEX", "FORMAT", "DEST_KEY", "WRITE_META", "SOURCE_KEY", "MV_ADD"):
        c = _report()
        c["transforms"][T][key] = "x"
        with pytest.raises(GuardrailBlock):
            conf_gate.check(c, JOB, ST)


@pytest.mark.parametrize(
    "key",
    [
        "INDEXED_EXTRACTIONS",
        "TIMESTAMP_FIELDS",
        "HEADER_FIELD_LINE_NUMBER",
        "FIELD_DELIMITER",
        "PREAMBLE_REGEX",
    ],
)
def test_q20_keys_stay_refused(key):
    with pytest.raises(GuardrailBlock):
        conf_gate.check(confs({key: "csv"}), JOB, ST)
    with pytest.raises(GuardrailBlock):
        gate(BASE | {key: "csv"})


def _tagged(tag: str) -> dict:
    et = f"parsemaxxing_{JOB}_auth"
    return confs(
        {},
        eventtypes={et: {"search": f"sourcetype={ST}"}},
        tags={f"eventtype={et}": {tag: "enabled"}},
    )


def test_tags_come_from_the_catalog_in_use():
    cat = Catalog({"Acme_Auth": normalize_model(model_json())}, "8.5.0", "library")
    conf_gate.check(_tagged("acmeauth"), JOB, ST, catalog=cat)
    conf_gate.check(_tagged("special"), JOB, ST, catalog=cat)
    # a bundled (v1) tag is not allowed when the run's catalog does not have it
    with pytest.raises(GuardrailBlock, match="tag web"):
        conf_gate.check(_tagged("web"), JOB, ST, catalog=cat)
    # default catalog: the bundled one
    conf_gate.check(_tagged("web"), JOB, ST)
    for bad in ("acmeauth ", "ACMEAUTH", "x", "tag=web", "special\n"):
        with pytest.raises(GuardrailBlock):
            conf_gate.check(_tagged(bad), JOB, ST, catalog=cat)
    with pytest.raises(GuardrailBlock):
        c = _tagged("acmeauth")
        c["tags"][next(iter(c["tags"]))]["acmeauth"] = "disabled"
        conf_gate.check(c, JOB, ST, catalog=cat)


def test_transform_keys_are_case_exact():
    c = _report()
    c["transforms"][T] = {"delims": '","', "FIELDS": '"a"'}
    with pytest.raises(GuardrailBlock, match="allowlist"):
        conf_gate.check(c, JOB, ST)


def test_exact_props_keys_in_another_case_are_blocked():
    with pytest.raises(GuardrailBlock, match="must be written CHARSET"):
        conf_gate.check(confs({"charset": "UTF-8"}), JOB, ST)
