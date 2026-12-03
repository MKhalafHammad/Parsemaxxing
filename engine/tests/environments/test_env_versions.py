import pytest

from parsemaxxing.environments import versions


@pytest.mark.parametrize("v", ["9.4.3", "10.1.9", "8.2"])
def test_below_minimum_gets_the_d10_message(v):
    assert versions.unsupported(v) == (
        f"Splunk Enterprise {v} is not supported; Parsemaxxing supports 10.2 and later"
    )


@pytest.mark.parametrize("v", ["10.2.0", "10.4", "10.6.1 build abc", "10.7.0", "11.0"])
def test_supported(v):
    assert versions.unsupported(v) is None


def test_unreadable_version_is_unsupported_without_echoing_it():
    msg = versions.unsupported("<script>")
    assert msg and "<script>" not in msg and "10.2 and later" in msg


@pytest.mark.parametrize(
    "splunk,minimum",
    [
        ("10.2.0", "6.3.0"),
        ("10.4.1", "6.3.0"),
        ("10.6.9", "6.3.0"),
        ("10.7.0", "8.5.0"),
        ("11.1", "8.5.0"),
    ],
)
def test_cim_minimum(splunk, minimum):
    assert versions.cim_minimum(splunk) == minimum


@pytest.mark.parametrize(
    "splunk,cim,ok",
    [
        ("10.2.1", "6.3.0", True),
        ("10.2.1", "6.2.9", False),
        ("10.6.0", "8.5.0", True),
        ("10.7.0", "6.3.0", False),
        ("10.7.0", "8.5.0", True),
        ("10.7.0", "8.4.12", False),
        ("10.2.0", "", False),
        ("9.4.0", "6.3.0", False),
    ],
)
def test_cim_problem(splunk, cim, ok):
    problem = versions.cim_problem(splunk, cim)
    assert (problem is None) is ok
    if not ok and versions.unsupported(splunk) is None:
        assert versions.cim_minimum(splunk) in problem


def test_mismatch_is_major_minor():
    assert not versions.mismatch("10.6.0", "10.6.3")
    assert versions.mismatch("10.4.0", "10.6.0")
    assert versions.mismatch("10.6.0", None)


def test_parse_is_bounded():  # appsec P17-L3
    assert versions.parse("10.6.1.12345") == ()
    assert versions.parse("1" * 500) == ()
    assert versions.parse("1234.5") == ()
    assert versions.parse("10.2.0.1234 build x") == (10, 2, 0, 1234)
    assert versions.parse("10.2.0.1.2") == ()
    assert versions.unsupported("9" * 500).startswith("Splunk Enterprise version could not be read")
