import ssl
from datetime import UTC, datetime

import pytest

from parsemaxxing.environments.connectivity import check_node, tls_context
from tests.environments.fakes import FakeTransport, entry, jwt

URL = "https://sh1.example.com:8089"
NOW = datetime(2026, 12, 1, tzinfo=UTC)
TOKEN = jwt(int(NOW.timestamp()) + 30 * 86400)


def splunk(version="10.6.1", caps=("search", "list_all_objects"), roles=("search_head",)):
    return {
        "authentication/current-context": (
            200,
            [entry({"username": "parsemaxxing_read", "capabilities": list(caps)})],
        ),
        "server/info": (200, [entry({"version": version, "server_roles": list(roles)})]),
        "server/roles": (200, [entry({"role_list": list(roles)})]),
    }


def names(check):
    return [(s["name"], s["ok"]) for s in check.steps]


def test_all_steps_pass_and_tls_is_verified_on_the_checked_address():
    t = FakeTransport(splunk())
    c = check_node(URL, TOKEN, needs={"search"}, transport=t, now=NOW)
    assert c.ok, c.steps
    assert [n for n, _ in names(c)] == [
        "dns",
        "tcp",
        "tls",
        "auth",
        "capabilities",
        "version",
        "roles",
        "token_expiry",
    ]
    assert c.splunk_version == "10.6.1" and c.roles == ["search_head"]
    assert c.expires_at and (c.expires_at - NOW).days == 30
    assert ("tls", "10.1.2.3", "sh1.example.com", True) in t.calls
    assert all(call[1] == "10.1.2.3" for call in t.calls)  # pinned: never re-resolved
    assert c.as_json()["expires_at"].startswith("2026-12-31")


def test_unsafe_resolution_stops_at_dns():
    t = FakeTransport(splunk(), addrs=["169.254.169.254"])
    c = check_node(URL, TOKEN, transport=t, now=NOW)
    assert names(c) == [("dns", False)] and not t.calls


def test_tcp_and_tls_failures_are_short_and_stop():
    c = check_node(URL, TOKEN, transport=FakeTransport(tcp_error=ConnectionRefusedError(111, "x")))
    assert names(c) == [("dns", True), ("tcp", False)]
    err = ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] secret detail")
    err.verify_code = 62
    c = check_node(URL, TOKEN, transport=FakeTransport(tls_error=err))
    assert names(c)[-1] == ("tls", False)
    assert c.steps[-1]["detail"] == "the certificate does not match the host name"


def test_bad_ca_pem():
    c = check_node(URL, TOKEN, ca_pem="not a pem", transport=FakeTransport(splunk()))
    assert names(c)[-1] == ("tls", False) and "PEM" in c.steps[-1]["detail"]


def test_tls_verification_on_by_default_and_off_only_when_asked():
    assert tls_context().verify_mode == ssl.CERT_REQUIRED and tls_context().check_hostname
    off = tls_context(verify_tls=False)
    assert off.verify_mode == ssl.CERT_NONE
    c = check_node(URL, TOKEN, verify_tls=False, transport=FakeTransport(splunk()), now=NOW)
    assert "NOT verified" in c.steps[2]["detail"]


def test_refused_token_never_echoed():
    t = FakeTransport({"authentication/current-context": (401, {"messages": [TOKEN]})})
    c = check_node(URL, TOKEN, transport=t, now=NOW)
    assert names(c)[-1] == ("auth", False) and not c.ok
    assert TOKEN not in repr(c.as_json())


def test_redirect_is_refused_not_followed():
    t = FakeTransport({"authentication/current-context": (302, {})})
    c = check_node(URL, TOKEN, transport=t, now=NOW)
    assert names(c)[-1] == ("auth", False) and "redirect" in c.steps[-1]["detail"]
    assert sum(1 for call in t.calls if call[0] == "get") == 1


def test_network_error_mid_test_is_short():
    t = FakeTransport(splunk())
    t.endpoints["server/info"] = (200, OSError("Traceback with 10.9.9.9 inside"))
    c = check_node(URL, TOKEN, transport=t, now=NOW)
    assert names(c)[-1] == ("version", False)
    assert "10.9.9.9" not in repr(c.as_json())


def test_missing_capabilities_and_old_version_reported_but_test_continues():
    t = FakeTransport(splunk(version="9.4.2", caps=("search",)))
    c = check_node(URL, TOKEN, needs={"search", "list_all_objects"}, transport=t, now=NOW)
    steps = {s["name"]: s for s in c.steps}
    assert not c.ok
    assert steps["capabilities"]["detail"] == "missing: list_all_objects"
    assert steps["version"]["detail"] == (
        "Splunk Enterprise 9.4.2 is not supported; Parsemaxxing supports 10.2 and later"
    )
    assert steps["token_expiry"]["ok"]


def test_token_expiry():
    expired = check_node(
        URL, jwt(int(NOW.timestamp()) - 1), transport=FakeTransport(splunk()), now=NOW
    )
    assert names(expired)[-1] == ("token_expiry", False)
    opaque = check_node(URL, "opaque-token", transport=FakeTransport(splunk()), now=NOW)
    assert opaque.ok and opaque.expires_at is None
    junk = check_node(URL, "a.%%%.b", transport=FakeTransport(splunk()), now=NOW)
    assert junk.expires_at is None


# --- appsec P17-M1: one deadline for the whole check; chunked, capped reads ---


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_dripping_body_hits_the_deadline():
    from parsemaxxing.environments.connectivity import NodeError, read_body

    clock = Clock()

    def drip(n):  # one byte every 9 s, forever
        clock.t += 9
        return b"x"

    with pytest.raises(NodeError, match="too slowly") as e:
        read_body(drip, deadline=clock.t + 30, clock=clock)
    assert e.value.step == "rest" and clock.t <= 1000 + 30 + 9


def test_oversized_body_refused_in_chunks():
    from parsemaxxing.environments.connectivity import CHUNK, NodeError, read_body

    sizes = []

    def flood(n):
        sizes.append(n)
        return b"x" * n

    with pytest.raises(NodeError, match="too large"):
        read_body(flood, deadline=float("inf"))
    assert set(sizes) == {CHUNK} and len(sizes) * CHUNK <= 2_000_000 + CHUNK


def test_slow_node_across_many_calls_stops_the_check():
    clock = Clock()

    class Slow(FakeTransport):
        def get(self, *a):
            clock.t += 16  # each call within its socket timeouts, the sum is not
            return super().get(*a)

    t = Slow(splunk())
    t.clock = clock
    c = check_node(URL, TOKEN, transport=t, now=NOW)
    assert not c.ok and c.steps[-1]["detail"] == "the node answered too slowly"
    assert sum(1 for call in t.calls if call[0] == "get") <= 4


def test_real_transport_refuses_to_start_after_deadline():
    from parsemaxxing.environments.connectivity import NodeError, Transport, tls_context

    clock = Clock()
    t = Transport()
    t.clock = clock
    t.start(30)
    clock.t += 31
    with pytest.raises(NodeError, match="too slowly"):
        t.get("192.0.2.1", 8089, "sh1.example.com", tls_context(), "/services/x", "tok")
    with pytest.raises(NodeError, match="too slowly"):
        t.tcp("192.0.2.1", 8089)


# --- appsec P17-L3: node-supplied names are bounded ---


def test_hostile_names_from_the_node_are_bounded():
    caps = ["search", "a b", "x" * 65, "<script>", 5, *(f"cap_{i}" for i in range(300))]
    t = FakeTransport(splunk(caps=caps, roles=["search_head", "evil role\n", None]))
    t.endpoints["authentication/current-context"] = (
        200,
        [entry({"username": "u" * 5000, "capabilities": caps})],
    )
    c = check_node(URL, TOKEN, transport=t, now=NOW)
    assert len(c.username) == 100
    assert len(c.capabilities) == 200 and "a b" not in c.capabilities
    assert all(len(x) <= 64 and " " not in x for x in c.capabilities)
    assert c.roles == ["search_head"]
