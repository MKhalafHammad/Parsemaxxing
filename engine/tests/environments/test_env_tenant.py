import pytest

from parsemaxxing.environments.tenant import SearchRefused, allowlist, conflicts, tenant_search

ALLOW = allowlist("cus_<client>_*", "acme", ["shared_acme_fw"])


def test_allowlist():
    assert ALLOW == ["cus_acme_*", "shared_acme_fw"]
    for bad in [("cus_*", "acme"), ("<client>_<client>", "acme"), ("cus_<client>_*", "ACME")]:
        with pytest.raises(ValueError):
            allowlist(*bad)
    for exc in (["*"], ["_internal"], ["cus acme"], ["x|y"]):
        with pytest.raises(ValueError):
            allowlist("cus_<client>_*", "acme", exc)


def test_base_search_is_code_owned_and_capped():
    spl = tenant_search(ALLOW, "cus_acme_web", "acme:web", "| stats count by host")
    assert spl == 'search index=cus_acme_web sourcetype="acme:web" | stats count by host | head 50'
    assert tenant_search(ALLOW, "shared_acme_fw", "WinEventLog:Security").startswith(
        'search index=shared_acme_fw sourcetype="WinEventLog:Security"'
    )


@pytest.mark.parametrize(
    "index",
    [
        "cus_globex_web",
        "cus_acmecorp_web",
        "cus_acme_*",
        "*",
        "cus_*",
        "_internal",
        "",
        "cus_acme_web OR index=cus_globex_web",
        "cus_acme_web\nindex=x",
        "CUS_ACME_WEB",
    ],
)
def test_index_outside_allowlist_or_wildcard_refused(index):
    with pytest.raises(SearchRefused):
        tenant_search(ALLOW, index, "acme:web")


@pytest.mark.parametrize(
    "pipeline",
    [
        "| search index=cus_globex_web",  # index= injected in the pipeline
        "| search INDEX = cus_globex_web",
        '| where index="cus_globex_web"',
        "| search index IN (cus_globex_web)",
        "OR index=cus_globex_web",  # not a pipeline
        " index=*",
        "| append [search index=cus_globex_web]",  # subsearch
        "| join host [| tstats count where index=* by host]",
        "| rest /services/data/indexes",  # rest
        "| tstats count where index=* by index",  # tstats
        "| union [search sourcetype=x]",
        "| stats count `all_indexes`",  # macro
        '| map search="search index=x"',
        "| delete",
        "| collect index=cus_acme_web",
        '| eval x="a" | multisearch [search *]',
        "\\| tstats count",
    ],
)
def test_pipeline_escapes_refused(pipeline):
    with pytest.raises(SearchRefused):
        tenant_search(ALLOW, "cus_acme_web", "acme:web", pipeline)


@pytest.mark.parametrize("st", ['acme:web" OR index=*', "acme web", "a|b", "a[b]", ""])
def test_sourcetype_injection_refused(st):
    with pytest.raises(SearchRefused):
        tenant_search(ALLOW, "cus_acme_web", st)


def test_bad_allowlist_entry_refused():
    with pytest.raises(SearchRefused):
        tenant_search(["*"], "cus_acme_web", "acme:web")


def test_conflicts():
    assert conflicts("cus_<client>_*", ["acme", "acmecorp", "globex"]) == []
    found = conflicts("cus_<client>*", ["acme", "acmecorp", "globex"])
    assert found == [{"customers": ["acme", "acmecorp"], "entries": ["cus_acme*", "cus_acmecorp*"]}]
    found = conflicts("cus_<client>_*", ["acme", "globex"], {"globex": ["cus_acme_fw"]})
    assert found == [{"customers": ["acme", "globex"], "entries": ["cus_acme_*", "cus_acme_fw"]}]
    found = conflicts(
        "cus_<client>_*", ["acme", "globex"], {"acme": ["x_*_shared"], "globex": ["x*"]}
    )
    assert found and found[0]["entries"] == ["x_*_shared", "x*"]


@pytest.mark.parametrize(  # appsec P17-L5: shared indexes never in a customer's allowlist
    "exc",
    [
        ["main"],
        ["summary"],
        ["notable"],
        ["risk"],
        ["history"],
        ["lastchanceindex"],
        ["m*"],
        ["ma*n"],
        ["no*"],
        ["r*k"],
        ["l*"],
        ["_audit"],
        ["_*"],
        ["cus_acme_x", "summ*"],
    ],
)
def test_shared_index_exceptions_refused(exc):
    with pytest.raises(ValueError, match=r"shared index|not a valid"):
        allowlist("cus_<client>_*", "acme", exc)


def test_shared_index_via_pattern_or_search_refused():
    with pytest.raises(ValueError, match="shared index"):
        allowlist("<client>*", "ma")  # ma* matches main
    with pytest.raises(SearchRefused):
        tenant_search(["cus_acme_*", "main"], "main", "acme:web")
    assert allowlist("cus_<client>_*", "acme", ["acme_mainframe"]) == [
        "cus_acme_*",
        "acme_mainframe",
    ]
