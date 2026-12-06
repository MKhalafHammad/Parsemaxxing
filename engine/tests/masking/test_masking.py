"""Masking rules (design 7.10 table, 7.19 strict pass) and the secret scan."""

import ipaddress
import re
import secrets
from pathlib import Path

import pytest

from parsemaxxing.masking import PLACEHOLDER, mask_lines, secret_scan, survivors

PK = "PRIVATE" + " KEY"  # built at runtime so secret scanners skip this test data

KEY = b"k" * 32


def one(line: str, key: bytes = KEY) -> str:
    return mask_lines([line], key)[0]


def test_ipv4_into_benchmark_range():
    out = one("src=192.0.2.10 dst=203.0.113.7.")
    for part in (out.split()[0][4:], out.split()[1][4:].rstrip(".")):
        assert ipaddress.IPv4Address(part) in ipaddress.IPv4Network("198.18.0.0/15")
    assert "192.0.2.10" not in out and out.endswith(".")


def test_ipv6_into_documentation_range():
    out = one("from fe80::1ff:fe23:4567:890a port 22")
    addr = out.split()[1]
    assert ipaddress.IPv6Address(addr) in ipaddress.IPv6Network("2001:db8::/32")
    assert "fe80" not in out


def test_timestamps_and_numbers_kept():
    line = "2026-12-04T10:00:00.123Z 12:34:56 bytes=4096 port=443"
    assert one(line) == line


def test_hostname_email_mac_user():
    out = one("h=srv1.corp.acme.com mail=bob@acme.com mac=aa:bb:cc:dd:ee:ff user=alice host=web01")
    assert "acme" not in out and "bob" not in out and "alice" not in out and "web01" not in out
    assert "aa:bb:cc:dd:ee:ff" not in out
    assert ".example.com" in out and "@example.com" in out and "host=host-" in out
    mac = out.split("mac=")[1].split()[0]
    assert len(mac.split(":")) == 6 and all(len(p) == 2 for p in mac.split(":"))


def test_file_names_not_hostnames():
    assert one("file=app.log conf=props.conf") == "file=app.log conf=props.conf"


def test_consistent_per_key_and_different_across_keys():
    lines = ["user=alice src=192.0.2.1", "login=alice dst=192.0.2.1"]
    a = mask_lines(lines, KEY)
    assert a[0].split()[0][5:] == a[1].split()[0][6:]
    assert a[0].split()[1][4:] == a[1].split()[1][4:]
    assert mask_lines(lines, b"z" * 32) != a


@pytest.mark.parametrize(
    "line,kind",
    [
        ("password=hunter2", "secret_value"),
        ('{"api_key": "abc def"}', "secret_value"),
        ("client_secret: s3cr3t", "secret_value"),
        ("Authorization: Basic dXNlcjpwYXNz", "authorization_header"),
        ("tok eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl", "jwt"),
        ("key AKIAABCDEFGHIJKLMNOP", "aws_access_key"),  # gitleaks:allow
        ("gh ghp_" + "a1B2" * 9, "github_token"),
        ("sess Zk9aQ2xvVnB4c1RyWm1KbEZ3dWdQeE5tY2JhcXk0", "high_entropy"),
    ],
)
def test_secrets_redacted_and_scanned(line, kind):
    assert kind in secret_scan(line)
    out = one(line)
    assert PLACEHOLDER in out
    assert secret_scan(out) == []


def test_private_key_block():
    lines = ["a", f"-----BEGIN RSA {PK}-----", "MIIabc", f"-----END RSA {PK}-----", "b"]
    assert "private_key" in secret_scan("\n".join(lines))
    assert mask_lines(lines, KEY) == ["a", PLACEHOLDER, PLACEHOLDER, PLACEHOLDER, "b"]


def test_strict_pass_long_free_text():
    line = 'msg="User alice failed to log in on Dec 04 from the console" code="ABC"'
    out = one(line)
    assert len(out) <= len(line) + 20 and "failed" not in out and "console" not in out
    assert "Dec 04" in out and 'code="ABC"' in out


def test_hex_digest_and_uuid_not_flagged():
    text = "sha=" + "ab12" * 16 + " id=550e8400-e29b-41d4-a716-446655440000"
    assert secret_scan(text) == []


def test_short_key_refused():
    with pytest.raises(ValueError):
        mask_lines(["x"], b"short")


@pytest.mark.parametrize(
    "line,gone",
    [
        (
            "Dec  4 10:00:00 web01 sshd[1]: Failed password for jdoe from 192.0.2.1",
            ["web01", "jdoe"],
        ),
        ("<34>Dec 14 10:00:00 dc01 auth: Invalid user admin from 192.0.2.9", ["dc01", "admin"]),
        ("2026-12-04T10:00:00Z fw01 logon ACME\\jdoe", ["fw01", "ACME", "jdoe"]),
        ("path=C:\\Users\\bjones\\AppData home=/home/bjones/x", ["bjones"]),
        ("msg=Login failed for Bob Jones src=192.0.2.1", ["Bob", "Jones"]),
        ("workstation=WS-JDOE-LAPTOP", ["JDOE"]),
        ("GET /p?employee=jdoe&ssn=123-45-6789 HTTP/1.1", ["jdoe", "123-45-6789"]),
        ("sid=" + "ab12" * 16, ["ab12ab12"]),
        ("tok=550e8400-e29b-41d4-a716-446655440000", ["550e8400"]),
        ("hdr basic dXNlcjpwYXNzd29yZA==", ["dXNlcjpwYXNzd29yZA"]),
        ("change pw Summer2024!", ["Summer2024"]),
        ("call +1 202-555-0143 or (202) 555-0199", ["555-0143", "555-0199"]),
        ("card 4111 1111 1111 1111", ["4111 1111"]),
    ],
)
def test_appsec_identifiers_masked(line, gone):
    out = one(line)
    for value in gone:
        assert value not in out


def test_shapes_and_timestamps_kept():
    out = one("tok=550e8400-e29b-41d4-a716-446655440000 epoch=1733306400123 date=2026-12-04")
    assert re.fullmatch(
        r"tok=[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", out.split()[0]
    )
    assert out.endswith("epoch=1733306400123 date=2026-12-04")
    assert one("card 4111 1111 1111 1112") == "card 4111 1111 1111 1112"  # not Luhn
    assert one("basic authentication failed") == "basic authentication failed"


def test_survivors_reports_positions_only():
    original = ['{"user": "alice", "dvc": "fw01"} acme_fw', "team=Globex failed"]
    masked = ['{"user": "user1", "dvc": "host-2"} acme_fw', "team=Globex failed"]
    found = survivors(original, masked, {"acme_fw"})
    assert found == ["line 2 col 6"]  # Globex; field names, keywords, allowed skipped
    assert all("Globex" not in f for f in found)
    assert survivors(original, masked, {"acme_fw", "globex"}) == []


def test_survivors_fail_closed_on_unmasked_text():
    lines = ["Dec  4 10:00:00 web01 sshd: Failed password for jdoe from 192.0.2.1"]
    assert len(survivors(lines, lines, set())) >= 2
    assert survivors(lines, mask_lines(lines, KEY), set()) == []
    # a shape the masker does not know is still caught, without its value
    odd = ["Dec  4 10:00:00 web01 sshd: Failed password for jdoe"]
    assert survivors(odd, mask_lines(odd, KEY), set()) == ["line 1 col 59"]


FIXTURES = Path(__file__).resolve().parents[2] / "parsemaxxing" / "generator" / "fixtures"
SAMPLES = sorted(p for p in FIXTURES.glob("acme_*") if not p.name.endswith(".manifest.json"))


@pytest.mark.parametrize("path", SAMPLES, ids=[p.name for p in SAMPLES])
def test_generator_fixtures_mask_with_no_survivors(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    masked = mask_lines(lines, secrets.token_bytes(32))
    sourcetype = "acme:" + path.stem.split("_")[1]
    assert survivors(lines, masked, {sourcetype}) == []
    assert secret_scan("\n".join(masked)) == []


H1_LINES = [
    ("Dec  4 10:00:00 web01 sshd[42]: Accepted publickey", ["web01"]),
    ("<34>1 2026-12-04T10:00:00Z dc01 app - - started", ["dc01"]),
    ("Failed password for jdoe from 192.0.2.5 port 22", ["jdoe"]),
    ("logon ACME\\jdoe type=3", ["jdoe"]),
    ("msg=Login failed for Bob Jones", ["Bob", "Jones"]),
    ("path=C:\\Users\\bjones\\x", ["bjones"]),
    ("workstation=WS-JDOE-LAPTOP", ["JDOE", "LAPTOP"]),
    ("GET /hr?employee=jdoe&ssn=123-45-6789 HTTP/1.1", ["jdoe", "123-45-6789"]),
    ("sid=" + "ab12" * 16, ["ab12" * 16]),
    ("csrf=550e8400-e29b-41d4-a716-446655440000", ["550e8400-e29b-41d4-a716-446655440000"]),
    ("auth header basic dXNlcjpwYXNzd29yZA== sent", ["dXNlcjpwYXNzd29yZA"]),
    ("msg=change pw Summer2024!", ["Summer2024"]),
    ("phone=+1-202-555-0143 desk", ["555-0143"]),
    ("card=4111 1111 1111 1111 amount=10", ["4111 1111 1111 1111"]),
    ("2026-12-04T10:00:00Z,192.0.2.1,jdoe,GET,allowed", ["jdoe"]),
]


@pytest.mark.parametrize("line,values", H1_LINES)
def test_h1_masked_or_flagged(line, values):
    masked = mask_lines([line], KEY)
    leaked = [v for v in values if v.lower() in masked[0].lower()]
    assert not leaked or survivors([line], masked, set())
    if any(c.isalpha() for v in values for c in v):  # digit-only values rely on mask_lines
        assert survivors([line], [line], set())  # an unmasked copy is always flagged


def test_survivors_skips_only_known_false_positive_shapes():
    original = ["2026-10-20T08:00:46.000Z rule=r11 dvc=fw01.example.com src=192.0.2.7 xxxx"]
    masked = ["2026-10-20T08:00:46.000Z rule=r11 dvc=host-1.example.com src=198.18.0.1 xxxx"]
    assert survivors(original, masked, set()) == []
    # a real-looking id or name of 4 chars with 2+ letters still counts
    assert survivors(["host dc01 jdoe"], ["host dc01 jdoe"], set()) == [
        "line 1 col 6",
        "line 1 col 11",
    ]


def test_csv_column_rule_masks_bare_words_only():
    out = one("2026-10-20T08:00:46Z,192.0.2.1,useralice,GET,allowed,https://a.example.com/x")
    assert "useralice" not in out and ",GET,allowed," in out
    assert one('a,b,"bob",c,d') == 'a,b,"bob",c,d'  # quoted CSV is left to survivors


@pytest.mark.parametrize("name", ["محمد", "Иван", "王小明", "王明", "김민준", "Zoë"])
def test_non_latin_names_flagged(name):
    line = f"login ok for {name} from 192.0.2.4"
    masked = mask_lines([line], KEY)
    assert name not in masked[0] or survivors([line], masked, set())


def test_pseudonym_shaped_real_values_and_digit_keys_flagged():
    csv = "2026-10-20T08:00:46Z,192.0.2.1,user1234567,GET,allowed"
    assert "user1234567" not in one(csv)  # the CSV column rule masks it too
    assert survivors([csv], [csv], set())  # and survivors flags it if it survived
    for line in ('{"hosts":{"acmedc01":{"up":1}}}', "GET /x?acmeuser7=1 HTTP/1.1"):
        assert survivors([line], [line], set())
    assert survivors(['{"hosts":{"acmedc01":1}}'], ['{"hosts":{"acmedc01":1}}'], {"acmedc01"}) == []


@pytest.mark.parametrize(
    "line",
    ["ts=1 secretuser=AIza" + "Q" * 35 + "xoxb-PmxQaSlack0003x", "tokenxoxb-user=AIza:@"],
)
def test_secret_pass_repeats_until_clean(line):
    assert secret_scan(one(line)) == []
