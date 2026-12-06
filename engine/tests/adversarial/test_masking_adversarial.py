"""Adversarial suite for masking (design 7.10 table, 7.19 strict pass; Phase 17b masked regression
sets). Every rule gets positive and near-miss cases; planted secrets must never survive; no
identifying value from a synthetic fixture survives; pseudonyms are keyed. Extends
engine/tests/masking. Synthetic values only: example.com and documentation addresses.
"""

import ipaddress
import json
import re
from pathlib import Path

import pytest

from parsemaxxing.masking import PLACEHOLDER, mask_lines, secret_scan

PK = "PRIVATE" + " KEY"  # built at runtime so secret scanners skip this test data

KEY = bytes(range(32))
OTHER = bytes(range(1, 33))
FIXTURES = Path(__file__).resolve().parents[2] / "parsemaxxing" / "generator" / "fixtures"

BENCH = ipaddress.ip_network("198.18.0.0/15")
DOC6 = ipaddress.ip_network("2001:db8::/32")
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d])")


def one(line: str, key: bytes = KEY) -> str:
    return mask_lines([line], key)[0]


# --- secrets: positive cases ---------------------------------------------------------------------

# (line, value that must not survive, scan kind)
SECRETS = [
    ("password=hunter2acme", "hunter2acme", "secret_value"),
    ("PASSWORD:hunter2acme", "hunter2acme", "secret_value"),
    ("db_passwd = 'hunter2acme'", "hunter2acme", "secret_value"),
    ("pwd=hunter2acme&next=1", "hunter2acme", "secret_value"),
    ('passphrase="correct horse battery"', "correct horse", "secret_value"),
    ('{"password":"hunter 2 acme"}', "hunter 2 acme", "secret_value"),
    ('{"client_secret": "globexsecret9"}', "globexsecret9", "secret_value"),
    ("session_token=initechtok42", "initechtok42", "secret_value"),
    ("x-api-key: initechkey42", "initechkey42", "secret_value"),
    ("apikey=initechkey42", "initechkey42", "secret_value"),
    ("access_key=initechkey42", "initechkey42", "secret_value"),
    ("private_key=initechkey42", "initechkey42", "secret_value"),
    ("credential=initechcred42", "initechcred42", "secret_value"),
    ("token:\tinitechtok42", "initechtok42", "secret_value"),
    ("Authorization: Basic YWNtZTpodW50ZXIy", "YWNtZTpodW50ZXIy", "authorization_header"),
    ("Authorization: Bearer acme.opaque.tok42", "acme.opaque.tok42", "authorization_header"),
    ("proxy-authorization=Negotiate acmetok42", "acmetok42", "authorization_header"),
    (
        "bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhY21lIn0.c2lnbmF0dXJlMQ",  # gitleaks:allow
        "eyJzdWIiOiJhY21lIn0",
        "jwt",
    ),
    ("key=AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE", "aws_access_key"),
    ("ASIAIOSFODNN7EXAMPLE used", "ASIAIOSFODNN7EXAMPLE", "aws_access_key"),
    ("ghp_" + "Ab1" * 12, "Ab1" * 12, "github_token"),
    ("gho_" + "Ab1" * 12, "Ab1" * 12, "github_token"),
    ("xoxb-0000000000-acmeexample", "acmeexample", "slack_token"),
    ("AIza" + "Syacme_example-0123456789abcdefghij", "Syacme_example", "google_api_key"),
    ("sk-acmeexample0123456789abc", "acmeexample0123456789", "api_secret_key"),
    ("blob Zk9aQ2xvVnB4c1RyWm1KbEZ3dWdQeE5tY2JhcXk0", "Zk9aQ2xvVnB4c1Ry", "high_entropy"),
]


@pytest.mark.parametrize("line,value,kind", SECRETS)
def test_secret_flagged_redacted_and_rescan_clean(line, value, kind):
    assert kind in secret_scan(line)
    out = one(line)
    assert value not in out and PLACEHOLDER in out
    assert secret_scan(out) == []


def test_secret_scan_never_returns_values():
    text = "\n".join(line for line, _, _ in SECRETS)
    for kind in secret_scan(text):
        assert re.fullmatch(r"[a-z0-9_]+", kind)
        assert all(value not in kind for _, value, _ in SECRETS)


@pytest.mark.parametrize(
    "header",
    [
        f"RSA {PK}",
        f"{PK}",
        f"EC {PK}",
        f"OPENSSH {PK}",
        f"ENCRYPTED {PK}",
        f"PGP {PK} BLOCK",
    ],
)
def test_private_key_block_every_line_redacted(header):
    lines = [
        "before 192.0.2.1",
        f"-----BEGIN {header}-----",
        "MIIEowIBAAKCAQEAacmeexamplebody",
        "Proc-Type: 4,ENCRYPTED",
        f"-----END {header}-----",
        "after",
    ]
    out = mask_lines(lines, KEY)
    assert out[1:5] == [PLACEHOLDER] * 4 and out[5] == "after"
    assert "192.0.2.1" not in out[0]
    assert "private_key" in secret_scan("\n".join(lines))
    assert secret_scan("\n".join(out)) == []


def test_unterminated_private_key_redacts_to_the_end():
    out = mask_lines([f"-----BEGIN {PK}-----", "MIIacme", "still key"], KEY)
    assert out == [PLACEHOLDER] * 3


# --- secrets: near misses (no flag; nothing a parser needs is destroyed) ---------------------

NOT_SECRETS = [
    "status=passed",
    "msg=authorization failed for request 42",
    "authorization_code_count=3",
    "keyboard=us monkey=1",
    "eyJhbGciOiJIUzI1NiJ9",  # one part, not a JWT
    "AKIAIOSFODNN7EXAMPL",  # 19 chars
    "akiaiosfodnn7example",
    "ghp_short",
    "ghx_" + "Ab1" * 12,
    "xoxb-short",
    "AIza" + "a" * 34,
    "sk-short",
    "sha256=" + "ab12cd34" * 8,
    "id=550e8400-e29b-41d4-a716-446655440000",
    "path=/var/log/acme/firewall/archive/2026/12/04/a.log",
    "abcdefghijklmnopqrstuvwxyzabcdefgh",  # no digits
    "Zk9aQ2xvVnB4c1RyWm1KbEZ3dWdQeE5",  # 31 chars
]


@pytest.mark.parametrize("line", NOT_SECRETS)
def test_near_miss_not_flagged(line):
    assert secret_scan(line) == []
    assert PLACEHOLDER not in one(line)


# --- classified values: positive cases -----------------------------------------------------------


@pytest.mark.parametrize(
    "addr", ["192.0.2.1", "198.51.100.255", "203.0.113.0", "192.0.2.255", "198.51.100.0"]
)
@pytest.mark.parametrize("fmt", ["src={}", "{}:443", "[{}]", '"{}"', "from {} port", "{},x", "{}."])
def test_ipv4_masked_into_benchmark_range(addr, fmt):
    out = one(fmt.format(addr))
    assert addr not in out
    found = IPV4.findall(out)
    assert len(found) == 1 and ipaddress.ip_address(found[0]) in BENCH
    assert out == fmt.format(found[0])  # surroundings untouched


@pytest.mark.parametrize(
    "addr",
    [
        "2001:db8::1",
        "fe80::1ff:fe23:4567:890a",
        "2001:0db8:0000:0000:0000:ff00:0042:8329",
        "::1",
        "2001:db8:85a3::8a2e:370:7334",
    ],
)
def test_ipv6_masked_into_documentation_range(addr):
    for fmt in ("dst={}", "[{}]:443", '"{}"', "from {} port 22"):
        out = one(fmt.format(addr))
        new = re.search(r"2001:db8:[0-9a-f:]+", out).group(0)
        assert ipaddress.ip_address(new) in DOC6 and new != addr.lower()
        assert out == fmt.format(new)


def test_ipv4_mapped_ipv6_fully_masked():
    out = one("src=::ffff:192.0.2.1 port 22")
    assert "0.2.1" not in out and "192" not in out
    ipaddress.ip_address(out.split("src=")[1].split()[0])  # still one valid address


def test_email_and_mac():
    out = one("mail=alice.smith+fw@mail.acme.example mac=00:1A:2B:3C:4D:5E alt=aa-bb-cc-dd-ee-ff")
    assert "alice" not in out and "acme" not in out
    assert re.search(r"mail=user\d+@example\.com ", out)
    mac1 = re.search(r"mac=(\S+)", out).group(1)
    mac2 = re.search(r"alt=(\S+)", out).group(1)
    assert re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", mac1) and mac1 != "00:1A:2B:3C:4D:5E"
    assert re.fullmatch(r"(?:[0-9a-f]{2}-){5}[0-9a-f]{2}", mac2) and mac2 != "aa-bb-cc-dd-ee-ff"


@pytest.mark.parametrize(
    "key",
    [
        "user",
        "username",
        "user_name",
        "uid",
        "login",
        "account",
        "account_name",
        "src_user",
        "dest_user",
        "suser",
        "duser",
        "USER",
        "UserName",
    ],
)
def test_user_keys(key):
    for fmt in ("{}=alice", '{}="alice"', '"{}": "alice"', "{}: alice"):
        out = one(fmt.format(key))
        assert "alice" not in out and re.search(r"user\d+", out)
        assert out.startswith(fmt.format(key).split("alice")[0])  # key and separator kept


def test_quoted_username_with_space_fully_masked():
    assert "smith" not in one('user="alice smith"')
    assert "smith" not in one('{"username":"alice smith"}')


@pytest.mark.parametrize(
    "key",
    [
        "host",
        "hostname",
        "host_name",
        "dvc",
        "dvc_host",
        "src_host",
        "dest_host",
        "shost",
        "dhost",
        "computer",
    ],
)
def test_host_keys(key):
    for fmt in ("{}=web01", '{}="web01"', '"{}": "web01"'):
        out = one(fmt.format(key))
        assert "web01" not in out and re.search(r"host-\d+", out)


@pytest.mark.parametrize(
    "fqdn",
    ["fw01.acme.example", "vpn01.example.com", "a.b.c.globex.example.org", "WEB01.INITECH.EXAMPLE"],
)
def test_fqdn_masked(fqdn):
    out = one(f"dvc={fqdn} url=https://{fqdn}/login")
    assert fqdn not in out and fqdn.lower() not in out.lower()
    assert re.fullmatch(r"dvc=host-\d+\.example\.com url=https://host-\d+\.example\.com/login", out)


def test_strict_pass_masks_long_quoted_free_text_keeps_shape():
    line = 'msg="Login failed for alice on Fri Dec 04 2026 at 10:00 UTC" code="E42"'
    out = one(line)
    body = re.search(r'msg="([^"]*)"', out).group(1)
    orig = re.search(r'msg="([^"]*)"', line).group(1)
    assert len(body) == len(orig) and "alice" not in body and "failed" not in body.lower()
    for kept in ("Fri", "Dec", "04", "2026", "10:00", "UTC"):
        assert kept in body
    assert [c.isspace() for c in body] == [c.isspace() for c in orig]
    assert out.endswith('code="E42"')


# --- classified values: near misses --------------------------------------------------------------

UNCHANGED = [
    "ts=12:34:56 t=12:34:56:78",
    "2026-12-04T10:00:00.123+05:30",
    "Dec  4 10:00:00",
    "version=192.0.2.4.5",  # five dotted parts: not an address
    "oid=1.3.6.1.4.1.9",  # intentional: an SNMP OID, never an address
    "v=10.2.0 bad=999.1.1.1 short=1.2.3",
    "file=app.log archive=data.tar.gz lib=libc.so conf=props.conf",
    "users=5 user_agent=curl login_time=3 guid=abc",
    "hostile=yes host_count=4 hosts=3",
    "e.g. i.e. a@b",
    "std::string Namespace::Class",
    "mac=aa:bb:cc:dd:ee bytes=4096 port=443 pid=4242",
    'note="short quoted text"',
    'id="NoWhitespaceInThisLongQuotedValue"',
]


@pytest.mark.parametrize("line", UNCHANGED)
def test_near_miss_kept_verbatim(line):
    assert one(line) == line


# --- planted secrets in mixed lines never survive ------------------------------------------------

PLANTED = {
    "password": "PmxPlantPw01",
    "token": "PmxPlantTok02",  # gitleaks:allow
    "auth": "UG14UGxhbnRBdXRoMDM",  # gitleaks:allow
    "aws": "AKIAPMXPLANT0EXAMPLE",
    "gh": "ghp_PmxPlant04" + "x1" * 13,
    "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJQbXhQbGFudDA1IjoxfQ.UG14UGxhbnQwNXNpZw",  # gitleaks:allow
    "slack": "xoxp-0000-PmxPlant06",
    "google": "AIzaPmxPlant07" + "_" * 25,
    "sk": "sk-PmxPlant08abcdefghijklmn",
    "entropy": "UG14UGxhbnQwOWhpZ2hFbnRyb3B5VmFsdWVYeXo5",
}


def _planted_lines() -> list[str]:
    p = PLANTED
    return [
        f"2026-12-04T10:00:00Z host=fw01 user=alice password={p['password']} src=192.0.2.10",
        f'{{"time":"2026-12-04T10:00:01Z","token":"{p["token"]}","src_ip":"198.51.100.7"}}',
        f"GET /api HTTP/1.1 Authorization: Basic {p['auth']} X-Fwd: 203.0.113.9",
        f"aws key {p['aws']} for bob@acme.example from 2001:db8::9",
        f"push {p['gh']} by user=carol",
        f"sso={p['jwt']} mac=00:1a:2b:3c:4d:5e",
        f"chat {p['slack']} dvc=sw01.globex.example",
        f"maps {p['google']} computer=WS-INITECH-7",
        f"llm {p['sk']} login=dave",
        f"blob {p['entropy']} end",
        f"-----BEGIN {PK}-----",
        "UG14UGxhbnRLZXkxMA",
        f"-----END {PK}-----",
    ]


@pytest.mark.parametrize("key", [KEY, OTHER, b"\0" * 16])
def test_planted_secrets_never_survive(key):
    lines = _planted_lines()
    out = mask_lines(lines, key)
    text = "\n".join(out)
    for name, value in PLANTED.items():
        assert value not in text, name
        assert "PmxPlant" not in text
    assert "UG14UGxhbnRLZXkxMA" not in text
    assert secret_scan(text) == []
    assert len(out) == len(lines)
    for v in (
        "192.0.2.10",
        "198.51.100.7",
        "203.0.113.9",
        "2001:db8::9",
        "acme.example",
        "alice",
        "bob",
        "carol",
        "dave",
        "fw01",
        "sw01",
        "WS-INITECH-7",
        "00:1a:2b:3c:4d:5e",
    ):
        assert v not in text, v


@pytest.mark.parametrize(
    "line",
    [
        '{"Authorization": "Bearer UG14UGxhbnRCZWFyZXI"}',
        '{"headers":{"authorization":"Basic UG14UGxhbnRCYXNpYw"}}',
        'authorization="Bearer UG14UGxhbnRRdW90ZWQ"',
    ],
)
def test_quoted_authorization_header(line):
    assert "authorization_header" in secret_scan(line)
    out = one(line)
    assert "UG14UGxhbnR" not in out and secret_scan(out) == []


@pytest.mark.parametrize(
    "line",
    ["<password>PmxXmlPw11</password>", "<Data Name='token'>PmxXmlTok12</Data>"],
)
def test_xml_element_secret(line):
    assert secret_scan(line) != []
    assert "PmxXml" not in one(line)


# --- synthetic fixtures: no identifying value survives, structure kept ---------------------------

FILE_NAME = re.compile(r"\.(log|conf|csv|js|html|php)$")
FQDN = re.compile(r"\b(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b")
EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
KEYED = re.compile(r'"?(user|src_user|host|dvc|gateway|computer)"?\s*[=:]\s*"?([^\s",}]+)')
FILES = [
    "acme_fw.log",
    "acme_fw_v2.log",
    "acme_vpn.json",
    "acme_proxy.csv",
    "acme_ssh.log",
    "acme_vpn_injected.json",
    "acme_vpn_notz.json",
]


def _identifiers(lines: list[str]) -> set[str]:
    found = set()
    for line in lines:
        found |= {a for a in IPV4.findall(line) if a.count(".") == 3}
        found |= set(EMAIL.findall(line))
        found |= {f for f in FQDN.findall(line) if not FILE_NAME.search(f)}
        found |= {v for k, v in KEYED.findall(line) if not v.startswith(("host-", "user"))}
    return found


@pytest.mark.parametrize("name", FILES)
def test_fixture_identifiers_do_not_survive(name):
    lines = (FIXTURES / name).read_text(encoding="utf-8").splitlines()
    assert lines
    out = mask_lines(lines, KEY)
    ids = _identifiers(lines)
    assert ids, "the fixture should carry identifiers"
    text = "\n".join(out)
    survivors = {i for i in ids if re.search(rf"(?<![\w.@-]){re.escape(i)}(?![\w@-]|\.\w)", text)}
    assert survivors == set()
    for addr in IPV4.findall(text):
        if addr.count(".") == 3:
            assert ipaddress.ip_address(addr) in BENCH
    assert len(out) == len(lines)
    assert secret_scan(text) == []


@pytest.mark.parametrize("name", ["acme_vpn.json", "acme_vpn_notz.json", "acme_vpn_injected.json"])
def test_json_fixture_stays_parseable_with_same_keys_and_times(name):
    lines = (FIXTURES / name).read_text(encoding="utf-8").splitlines()
    for before, after in zip(lines, mask_lines(lines, KEY), strict=True):
        a, b = json.loads(before), json.loads(after)
        assert list(a) == list(b)
        for k in ("time", "event_id", "type", "result"):
            if k in a:
                assert a[k] == b[k]


def test_kv_fixture_keeps_fields_and_timestamps():
    lines = (FIXTURES / "acme_fw_v2.log").read_text(encoding="utf-8").splitlines()
    for before, after in zip(lines, mask_lines(lines, KEY), strict=True):
        ka = [kv.split("=", 1)[0] for kv in before.split()]
        kb = [kv.split("=", 1)[0] for kv in after.split()]
        assert ka == kb
        da, db = (
            dict(kv.split("=", 1) for kv in before.split()),
            dict(kv.split("=", 1) for kv in after.split()),
        )
        for k in ("ts", "action", "proto", "sport", "dport", "bytes", "rule"):
            assert da[k] == db[k]


def test_csv_fixture_keeps_columns_and_timestamps():
    lines = (FIXTURES / "acme_proxy.csv").read_text(encoding="utf-8").splitlines()
    for before, after in zip(lines, mask_lines(lines, KEY), strict=True):
        a, b = before.split(","), after.split(",")
        assert len(a) == len(b) and a[0] == b[0] and a[6:9] == b[6:9]


def test_syslog_header_timestamp_kept():
    line = (
        "Oct 20 08:00:36 bastion01 sshd[8014]: Failed password for bob from 192.0.2.218 port 27237"
    )
    out = one(line)
    assert out.startswith("Oct 20 08:00:36 ") and "sshd[8014]:" in out and "port 27237" in out


# --- keyed consistency ---------------------------------------------------------------------------


def test_same_key_consistent_across_lines_and_calls():
    lines = [
        "src=192.0.2.5 user=alice host=web01 mac=00:1a:2b:3c:4d:5e dvc=fw.acme.example",
        "dst=192.0.2.5 login=alice dvc=web01 addr=00:1a:2b:3c:4d:5e h=fw.acme.example",
    ]
    a = mask_lines(lines, KEY)
    assert a == mask_lines(lines, KEY)
    for pat in (
        r"198\.1[89]\.\d+\.\d+",
        r"user\d+",
        r"host-\d+\b(?!\.)",
        r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}",
        r"host-\d+\.example\.com",
    ):
        assert re.findall(pat, a[0]) == re.findall(pat, a[1]), pat


def test_case_insensitive_identity_for_users_and_hosts():
    a = mask_lines(["user=Alice host=WEB01", "user=alice host=web01"], KEY)
    assert a[0] == a[1]


def test_different_keys_differ_and_same_value_different_kind_differ():
    lines = ["src=192.0.2.5 user=alice host=web01 mail=alice@acme.example dvc=fw.acme.example"]
    a, b = mask_lines(lines, KEY), mask_lines(lines, OTHER)
    for pat in (r"198\.1[89]\.\d+\.\d+", r"user=user\d+", r"host=host-\d+", r"host-\d+\.example"):
        assert re.search(pat, a[0]).group(0) != re.search(pat, b[0]).group(0), pat


def test_distinct_values_rarely_collide():
    lines = [f"src=192.0.2.{i} user=u{i}" for i in range(256)]
    out = mask_lines(lines, KEY)
    assert len({re.search(r"src=(\S+)", x).group(1) for x in out}) >= 250
    assert len({re.search(r"user=(\S+)", x).group(1) for x in out}) == 256


@pytest.mark.parametrize("key", [b"", b"x" * 15, "k" * 32, None, bytearray(32)])
def test_weak_or_wrong_key_refused(key):
    with pytest.raises(ValueError):
        mask_lines(["x"], key)


def test_masking_is_idempotent_on_its_own_output():
    out = mask_lines(_planted_lines(), KEY)
    again = mask_lines(out, KEY)
    assert secret_scan("\n".join(again)) == []
    assert len(again) == len(out)


# --- appsec P17b-H1: free-text identifiers and secrets never reach a stored set -----------------

HEX64 = "9f" * 4 + "0123456789abcdef" * 3 + "c0ffee11"
H1 = [
    ("Dec  4 10:00:00 web01 sshd[42]: Accepted publickey", ["web01"]),
    ("<34>1 2026-12-04T10:00:00Z dc01 app - - started", ["dc01"]),
    ("Failed password for jdoe from 192.0.2.5 port 22", ["jdoe"]),
    ("logon ACME\\jdoe type=3", ["jdoe"]),
    ("msg=Login failed for Bob Jones", ["Bob", "Jones"]),
    ("path=C:\\Users\\bjones\\x", ["bjones"]),
    ("workstation=WS-JDOE-LAPTOP", ["JDOE", "LAPTOP"]),
    ("GET /hr?employee=jdoe&ssn=123-45-6789 HTTP/1.1", ["jdoe", "123-45-6789"]),
    (f"sid={HEX64}", [HEX64]),
    ("csrf=550e8400-e29b-41d4-a716-446655440000", ["550e8400-e29b-41d4-a716-446655440000"]),
    ("auth header basic dXNlcjpwYXNzd29yZA== sent", ["dXNlcjpwYXNzd29yZA"]),
    ("msg=change pw Summer2024!", ["Summer2024"]),
    ("phone=+1-202-555-0143 desk", ["555-0143", "202-555"]),
    ("card=4111 1111 1111 1111 amount=10", ["4111 1111 1111 1111"]),
    ("card=4111111111111111 amount=10", ["4111111111111111"]),
]


@pytest.mark.parametrize("line,values", H1)
def test_h1_values_do_not_survive_masking(line, values):
    out = one(line)
    for v in values:
        assert v.lower() not in out.lower(), (v, out)


@pytest.mark.parametrize("line,values", H1)
def test_h1_survivors_flag_any_value_masking_missed(line, values):
    """survivors() is fail-closed (plain words count too); what matters is that a value that
    survived masking is always among the reported positions."""
    from parsemaxxing.masking import survivors

    masked = mask_lines([line], KEY)
    found = {
        int(re.fullmatch(r"line 1 col (\d+)", f).group(1)) - 1
        for f in survivors([line], masked, set())
    }
    for v in values:
        at = masked[0].lower().find(v.lower())
        if at >= 0:  # the masking test above fails too; survivors must still catch it
            assert any(at <= c < at + len(v) for c in found), v


def test_survivors_reports_positions_never_values():
    from parsemaxxing.masking import survivors

    original = ["msg=Login failed for Bob Jones on WS-JDOE-LAPTOP"]
    leaky = ["msg=Login failed for Bob Jones on host-1"]  # an unmasked copy
    found = survivors(original, leaky, set())
    assert found and all(re.fullmatch(r"line \d+ col \d+", f) for f in found)
    assert not any(w in " ".join(found).lower() for w in ("bob", "jones", "login"))
    # an allowed word (a field name or value the package itself names) is not a survivor
    assert survivors(["action=accept"], ["action=accept"], {"accept"}) == []


def test_survivors_case_insensitive_and_fails_closed():
    from parsemaxxing.masking import survivors

    assert survivors(["user BJONES"], ["user bjones"], set())
    assert survivors(["x"], [], set()) == [] and survivors([], ["anything"], set()) == []


@pytest.mark.parametrize(
    "line",
    [
        "Failed password for jdoe from 192.0.2.5 port 22",
        "msg=Login failed for Bob Jones",
        "workstation=WS-JDOE-LAPTOP",
        "logon ACME\\jdoe type=3",
    ],
)
def test_survivors_catch_an_unmasked_copy(line):
    from parsemaxxing.masking import survivors

    assert survivors([line], [line], set())


@pytest.mark.xfail(
    strict=True,
    reason="by design: survivors() skips tokens without a letter; digit-only values (card, "
    "phone, SSN) are caught by the mask_lines rules, not by survivors",
)
@pytest.mark.parametrize(
    "line",
    ["card=4111111111111111 amount=10", "ssn=123-45-6789 ok=1", "phone=+1-202-555-0143 ok=1"],
)
def test_survivors_catch_unmasked_digit_only_values(line):
    from parsemaxxing.masking import survivors

    assert survivors([line], [line], set())


@pytest.mark.parametrize(
    "line",
    [
        '{"time":"2026-10-20T08:00:23+00:00","user":"bob@example.com","src_ip":"198.51.100.198"}',
        "ts=2026-10-20T08:00:38.000Z action=accept src_ip=192.0.2.53",
        "2026-10-20T08:00:46Z,198.51.100.49,GET",
    ],
)
def test_survivors_ignore_kept_timestamps(line):
    from parsemaxxing.masking import survivors

    assert survivors([line], mask_lines([line], KEY), set()) == []


@pytest.mark.parametrize("name", ["acme_ssh.log"])
def test_survivors_clean_on_a_masked_fixture(name):
    from parsemaxxing.masking import survivors

    lines = (FIXTURES / name).read_text(encoding="utf-8").splitlines()
    assert survivors(lines, mask_lines(lines, KEY), set()) == []


@pytest.mark.parametrize(
    "line",
    [
        "ts=1 secretuser=AIza" + "Q" * 35 + "xoxb-PmxQaSlack0003x",
        "tokenxoxb-user=AIza:@",
    ],
)
def test_masking_output_always_scans_clean(line):
    assert secret_scan(one(line)) == []
