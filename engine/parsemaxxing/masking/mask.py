"""Mask sample lines and scan for secrets (design 7.10 masking table, 7.19 strict pass).

Order per line: private key blocks, then secrets (fixed placeholder), then one combined pass for
the classified values (email, MAC, IPv6, IPv4, user and host keys, hostnames) so no replacement
is rescanned, then the strict pass over long quoted free text. Pseudonyms come from
HMAC-SHA256(key, kind:value): consistent for one key, unlinkable without it. Timestamps,
numbers, field names and structure are kept so parsing still works.
"""

import hashlib
import hmac
import ipaddress
import math
import re
from collections import Counter

PLACEHOLDER = "[REDACTED]"

_BEGIN_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----")
_END_KEY = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----")

_SENSITIVE_KEYS = (
    r"password|passwd|pwd|passphrase|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|"
    r"credential"
)

# (finding kind, pattern); the whole match is replaced unless the pattern has "v" (and "u") groups,
# which then are replaced and the rest of the match kept.
_SECRETS = [
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("api_secret_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    (
        "authorization_header",
        re.compile(
            r"(?i)\b(?:proxy-)?authorization[\"']?\s*[:=]\s*[\"']?"
            r"(?P<v>\[REDACTED\]|(?:[A-Za-z]+\s+)?[^\s\"',;]+)"
        ),
    ),
    (
        "url_credentials",
        re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://(?P<u>[^\s:/@]+):(?P<v>[^\s/@]+)(?=@)"),
    ),
    (
        "secret_value",
        re.compile(
            rf"(?i)(?:\b[\w.-]*(?:{_SENSITIVE_KEYS})[\w.-]*|\bpass)[\"']?\s*[=:]\s*"
            r"(?P<v>\[REDACTED\]|\"[^\"]*\"|'[^']*'|[^\s,;&\"'}\]]+)"
        ),
    ),
    (  # <password>v</password>
        "secret_value",
        re.compile(
            rf"(?i)<(?:[\w.-]+:)?[\w.-]*(?:{_SENSITIVE_KEYS})[\w.-]*(?:\s[^>]*)?>"
            r"(?P<v>[^<]+)(?=</)"
        ),
    ),
    (  # <Data Name='token'>v</Data>
        "secret_value",
        re.compile(
            rf"(?i)<[\w.:-]+\s+Name\s*=\s*[\"'][\w.-]*(?:{_SENSITIVE_KEYS}|pass)[\w.-]*[\"']\s*>"
            r"(?P<v>[^<]+)(?=<)"
        ),
    ),
    (  # unlabelled "basic dXNl..." / "Bearer abc.def" (token has a digit or base64 symbol)
        "authorization_header",
        re.compile(
            r"(?i)\b(?:basic|bearer)\s+(?P<v>\[REDACTED\]|(?=\S*[0-9+/=])[A-Za-z0-9+/._~-]{8,}={0,2})"
        ),
    ),
    (  # "change pw Summer2024!": a password word then a value with a digit or symbol
        "secret_value",
        re.compile(
            r"(?i)\b(?:password|passwd|pwd|pw|pass)\s+(?:is\s+|to\s+)?"
            r"(?P<v>\[REDACTED\]|(?=\S*[\d!@#$%^&*])[^\s\"']{4,})"
        ),
    ),
]
_ENTROPY_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{32,}={0,2}")

_USER_KEYS = (
    r"user|username|user_name|uid|login|account|account_name|account\s?name|src_user|dest_user|"
    r"suser|duser|targetusername|subjectusername"
)
_HOST_KEYS = (
    r"host|hostname|host_name|dvc|dvc_host|src_host|dest_host|shost|dhost|computer|computername|"
    r"workstation|workstation_name|workstationname|src_nt_host|dest_nt_host"
)
_KV = r"\"?\s*[=:]\s*\"?"
_FILE_EXT = {"log", "txt", "conf", "json", "xml", "csv", "exe", "dll", "py", "js", "html", "php"}
_FILE_EXT |= {"gz", "zip", "tgz", "tar", "sh", "jar", "class", "java", "so", "ini", "yml", "yaml"}

# One pass, leftmost match wins, then the first alternative: nothing replaced is rescanned.
_CLASSIFIED = re.compile(
    # syslog header host: "<13>Dec  4 10:00:00 web01 ..." or "2026-12-04T10:00:00Z web01 ..."
    r"(?P<slpre>^(?:<\d{1,3}>(?:\d\s+)?)?(?:[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}|"
    r"\d{4}-\d{2}-\d{2}T\S+)\s+)(?P<slhost>[A-Za-z][\w-]*)(?=\s)"
    r"|(?<=[?&])(?P<qkey>[\w.\[\]-]+=)(?P<qval>[^&#\s\"'<>]+)"
    r"|(?P<email>\b[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,63}\b)"
    r"|(?P<uuid>\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b)"
    r"|(?P<mac>\b[0-9A-Fa-f]{2}(?P<sep>[:-])(?:[0-9A-Fa-f]{2}(?P=sep)){4}[0-9A-Fa-f]{2}\b)"
    r"|(?P<ipv6>(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}"
    r"(?:(?:\d{1,3}\.){3}\d{1,3}|[0-9A-Fa-f]{0,4})(?![\w:]))"
    r"|(?P<ipv4>(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d))"
    # card-like: 13-19 digits starting 3-6 (epoch milliseconds start with 1), Luhn checked
    r"|(?P<card>(?<![\d.-])[3-6](?:[ -]?\d){12,18}(?![\d.]))"
    r"|(?P<phone>(?<![\w.+-])(?:\+\d{1,3}[ .-]?\(?\d{1,4}\)?(?:[ .-]?\d{2,4}){2,4}|"
    r"\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}|\d{3}-\d{2}-\d{4})(?![\w.-]))"
    r"|(?P<hexrun>\b(?=[0-9]*[A-Fa-f])[0-9A-Fa-f]{16,}\b)"
    r"|(?P<wpre>(?i:\b[A-Z]:\\{1,2}(?:Users|Documents and Settings)\\{1,2}|/home/|/Users/))"
    r"(?P<wuser>[^\\/\s\"']+)"
    r"|(?P<dom>(?<![\\:\w])[A-Za-z][\w-]*)(?P<dsep>\\{1,2})(?P<duser>[A-Za-z][\w.$-]*)"
    r"|(?P<sshpre>(?i:\b(?:for|invalid user)\s+(?:invalid\s+user\s+)?))"
    r"(?P<sshuser>[A-Za-z][\w.-]*)(?=\s+from\b)"
    rf"|(?i:\b(?P<ukey>{_USER_KEYS})[\"']?\s*[=:]\s*)"
    r"(?:(?P<uq>[\"'])(?P<quser>[^\"']+)(?P=uq)|(?P<user>[^\s\"',;&=]+))"
    rf"|(?i:\b(?P<hkey>{_HOST_KEYS}){_KV})(?P<host>[A-Za-z][A-Za-z0-9-]*)(?![\w.:-])"
    r"|(?P<fqdn>\b(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}\b)"
)

STRICT_MIN = 24  # a quoted value this long with whitespace is free text
_QUOTED = re.compile(rf"\"([^\"]{{{STRICT_MIN},}})\"|'([^']{{{STRICT_MIN},}})'")
# unquoted free-text tail after a message-style key, up to the next "key=" or the line end
_TAIL = re.compile(
    r"(?i)(\b(?:msg|message|reason|description|desc|text|details?|comment|summary)\s*[=:]\s*)"
    r"([^\"'\s][^=]*?)(?=\s+[\w.-]+\s*=|\s*$)"
)
_KEEP_WORDS = re.compile(
    r"(?i)\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|mon|tue|wed|thu|fri|sat|sun|"
    r"utc|gmt|am|pm)\b|\d+|\b[TZ]\b"
)


def _n(key: bytes, kind: str, value: str) -> int:
    digest = hmac.new(key, f"{kind}:{value}".encode(), hashlib.sha256).digest()
    return int.from_bytes(digest[:4], "big")


def _hex(key: bytes, kind: str, value: str, count: int) -> str:
    return hmac.new(key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()[:count]


def _shape(key: bytes, kind: str, value: str, hexonly: bool = False) -> str:
    """Same length and format: each digit, letter (case kept) or hex digit replaced from an HMAC
    stream; punctuation kept."""
    stream, i = b"", 0
    while len(stream) < len(value):
        stream += hmac.new(key, f"{kind}:{i}:{value}".encode(), hashlib.sha256).digest()
        i += 1
    out = []
    for c, b in zip(value, stream, strict=False):
        if hexonly and c in "0123456789abcdefABCDEF":
            h = "0123456789abcdef"[b % 16]
            out.append(h.upper() if c.isupper() else h)
        elif c.isdigit():
            out.append(str(b % 10))
        elif c.isascii() and c.isalpha():
            out.append(chr((65 if c.isupper() else 97) + b % 26))
        else:
            out.append(c)
    return "".join(out)


def _luhn(digits: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(digits)):
        d = int(c) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def _entropy(token: str) -> float:
    counts = Counter(token)
    return -sum(c / len(token) * math.log2(c / len(token)) for c in counts.values())


def _high_entropy(token: str) -> bool:
    return (
        any(c.isdigit() for c in token)
        and any(c.isalpha() for c in token)
        and _entropy(token) > 4.3  # above any hex digest or UUID; random base64 sits near 5
    )


def _redact(m: re.Match) -> str:
    if "v" not in m.re.groupindex:
        return PLACEHOLDER
    text, base = m.group(0), m.start()
    for g in ("v", "u"):  # right to left so the earlier span's offsets still hold
        if g not in m.re.groupindex:
            continue
        v = m.group(g)
        quote = v[0] if v[:1] in ('"', "'") else ""
        s, e = m.start(g) - base, m.end(g) - base
        text = text[:s] + f"{quote}{PLACEHOLDER}{quote}" + text[e:]
    return text


def _classified(key: bytes, m: re.Match) -> str:
    value = m.group(0)
    if PLACEHOLDER in (m.group("user"), m.group("quser")):
        return value  # a redacted secret stays redacted, never a pseudonym
    if m.group("slhost") is not None:
        return f"{m.group('slpre')}host-{_n(key, 'host', m.group('slhost').lower())}"
    if m.group("qval") is not None:
        qval = m.group("qval")
        return m.group("qkey") + (qval if qval == PLACEHOLDER else _shape(key, "query", qval))
    if m.group("uuid") or m.group("hexrun"):
        return _shape(key, "hex", value, hexonly=True)
    if m.group("card"):
        digits = re.sub(r"\D", "", value)
        return _shape(key, "card", value) if _luhn(digits) else value
    if m.group("phone"):
        return _shape(key, "phone", value)
    if m.group("wuser") is not None:
        return f"{m.group('wpre')}user{_n(key, 'user', m.group('wuser').lower())}"
    if m.group("duser") is not None:
        dom = f"dom{_n(key, 'domain', m.group('dom').lower())}"
        return f"{dom}{m.group('dsep')}user{_n(key, 'user', m.group('duser').lower())}"
    if m.group("sshuser") is not None:
        return f"{m.group('sshpre')}user{_n(key, 'user', m.group('sshuser').lower())}"
    if m.group("email"):
        return f"user{_n(key, 'user', value.split('@')[0].lower())}@example.com"
    if m.group("mac"):
        sep = m.group("sep")
        h = _hex(key, "mac", value.lower().replace(sep, ""), 12)
        out = sep.join(h[i : i + 2] for i in range(0, 12, 2))
        return out.upper() if value.isupper() else out
    if m.group("ipv6"):
        try:
            ip = ipaddress.IPv6Address(value)
        except ValueError:
            return value  # a timestamp or other colon run, not an address
        h = _hex(key, "ipv6", ip.exploded, 24)
        return "2001:db8:" + ":".join(h[i : i + 4] for i in range(0, 24, 4))
    if m.group("ipv4"):
        try:
            ipaddress.IPv4Address(value)
        except ValueError:
            return value
        n = _n(key, "ipv4", value)
        return f"198.{18 + (n >> 16 & 1)}.{n >> 8 & 255}.{n & 255}"
    if m.group("quser") is not None:
        q, prefix = m.group("uq"), value[: m.start("uq") - m.start()]
        return f"{prefix}{q}user{_n(key, 'user', m.group('quser').lower())}{q}"
    if m.group("user") is not None:
        prefix = value[: m.start("user") - m.start()]
        return f"{prefix}user{_n(key, 'user', m.group('user').lower())}"
    if m.group("host") is not None:
        prefix = value[: m.start("host") - m.start()]
        return f"{prefix}host-{_n(key, 'host', m.group('host').lower())}"
    if value.rsplit(".", 1)[-1].lower() in _FILE_EXT:
        return value  # a file name, not a host
    return f"host-{_n(key, 'host', value.lower())}.example.com"


def _free_text(body: str) -> str:
    """Letters -> x at the same length; digits, punctuation, month and day names kept."""
    out = ["x" if c.isalpha() else c for c in body]
    for k in _KEEP_WORDS.finditer(body):
        out[k.start() : k.end()] = body[k.start() : k.end()]
    return "".join(out)


def _strict(m: re.Match) -> str:
    q = '"' if m.group(1) is not None else "'"
    body = m.group(1) if m.group(1) is not None else m.group(2)
    return q + _free_text(body) + q if any(c.isspace() for c in body) else m.group(0)


def _tail(m: re.Match) -> str:
    body = m.group(2)
    return m.group(1) + (_free_text(body) if any(c.isspace() for c in body) else body)


_BARE_WORD = re.compile(r"[A-Za-z][A-Za-z0-9._-]{1,63}")


def _columns(key: bytes, line: str) -> str:
    """Header-less CSV (3+ commas, no quotes, no key=value): a column holding one bare word that
    is not a common keyword (a user, host or other name in an unlabelled column) -> id<n>."""
    if line.count(",") < 3 or any(c in line for c in "\"'={"):
        return line
    cols = line.split(",")
    for i, col in enumerate(cols):
        word = col.strip()
        if (
            _BARE_WORD.fullmatch(word)
            and word.lower() not in _KEYWORDS
            and word.rsplit(".", 1)[-1].lower() not in _FILE_EXT
        ):
            cols[i] = col.replace(word, f"id{_n(key, 'id', word.lower())}")
    return ",".join(cols)


SECRET_ROUNDS = 5


def _redact_secrets(line: str) -> str:
    """Repeat the secret pass until nothing changes: a placeholder can give a glued-on token a
    new word boundary. Still changing after the bound -> the whole line is redacted."""
    for _ in range(SECRET_ROUNDS):
        before = line
        for _, pattern in _SECRETS:
            line = pattern.sub(_redact, line)
        line = _ENTROPY_TOKEN.sub(
            lambda m: PLACEHOLDER if _high_entropy(m.group(0)) else m.group(0), line
        )
        if line == before:
            return line
    return PLACEHOLDER


def mask_lines(lines: list[str], key: bytes) -> list[str]:
    """Mask every line; the same value maps to the same fake value for the same key."""
    if not isinstance(key, bytes) or len(key) < 16:
        raise ValueError("the masking key must be at least 16 random bytes")
    out, in_key = [], False
    for line in lines:
        if in_key or _BEGIN_KEY.search(line):
            in_key = not _END_KEY.search(line)
            out.append(PLACEHOLDER)
            continue
        line = _redact_secrets(line)
        line = _columns(key, _CLASSIFIED.sub(lambda m: _classified(key, m), line))
        out.append(_TAIL.sub(_tail, _QUOTED.sub(_strict, line)))
    return out


def secret_scan(text: str) -> list[str]:
    """Finding kinds (never the values), sorted; an empty list means clean."""
    found = set()
    if _BEGIN_KEY.search(text):
        found.add("private_key")
    for kind, pattern in _SECRETS:
        for m in pattern.finditer(text):
            v = m.group("v").strip("\"'") if "v" in pattern.groupindex else m.group(0)
            if v != PLACEHOLDER and not v.endswith(PLACEHOLDER):
                found.add(kind)
    if any(_high_entropy(m.group(0)) for m in _ENTROPY_TOKEN.finditer(text)):
        found.add("high_entropy")
    return sorted(found)


# survivors(): an independent check that does not reuse the masker's patterns.
_TOKEN = re.compile(r"\w+")  # Unicode: Arabic, Cyrillic, CJK names are tokens too
_KEYWORDS = frozenset(
    # structure and English glue
    "the and for from with not was has had are were but via into out off one all any per our "
    "this that then than when where which who what why how has have been being "
    # log levels and outcomes
    "info information warn warning error err debug trace fatal critical crit notice alert emerg "
    "emergency success successful succeeded failed failure fail denied deny allowed allow "
    "accepted accept rejected reject blocked block dropped drop permit permitted ok true false "
    "null none unknown invalid valid yes "
    # common verbs and nouns of auth and network logs
    "login logon logoff logout signin signout session sessions connection connections connect "
    "connected disconnect disconnected opened open closed close started start stopped stop "
    "request response status user users host port password publickey authentication auth "
    "action event events type source destination src dst dest protocol service process pid "
    "bytes packets duration count time timestamp date level message msg reason result code "
    # protocols and methods
    "tcp udp icmp http https ssh ssh2 sshd tls ssl dns ftp smtp imap pop3 ldap rdp smb ntp "
    "get post put delete head options patch "
    # months, days, zones
    "jan feb mar apr may jun jul aug sep oct nov dec january february march april june july "
    "august september october november december mon tue wed thu fri sat sun monday tuesday "
    "wednesday thursday friday saturday sunday utc gmt "
    # user-agent products and common web path words
    "mozilla linux windows macintosh intel applewebkit khtml like gecko chrome safari firefox "
    "edge x86_64 curl wget python requests java okhttp updater agent api static app apps items "
    "docs help search index home assets images img css cdn www login logout admin "
    # the masker's own output
    "redacted example com net org".split()
)


# Documentation domains and addresses are fake by definition: removed before comparing.
_DOC = re.compile(
    r"(?i)\b(?:[a-z0-9-]+\.)*example\.(?:com|net|org)\b"
    r"|(?<![\d.])(?:192\.0\.2|198\.51\.100|203\.0\.113)\.\d{1,3}(?![\d])"
    r"|\b2001:db8:[0-9a-f:]*"
)
_GENERATED = re.compile(r"(?i)x{2,}|host|user|dom|redacted")
_TIME_PART = re.compile(r"(?i)\d*[tz]\d*")  # 20T08, 000Z: timestamp pieces kept by design


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in _TOKEN.findall(_DOC.sub(" ", text))}


def _not_identifier(tok: str) -> bool:
    return (
        len(tok) < (3 if tok.isascii() else 2)  # two-character CJK and Hangul names are common
        or not any(c.isalpha() for c in tok)
        or (len(tok) <= 4 and sum(c.isalpha() for c in tok) <= 1)  # r11, x11: short ids
        or bool(_GENERATED.fullmatch(tok) or _TIME_PART.fullmatch(tok))
        or tok in _KEYWORDS
    )


def _field_name(line: str, s: int, e: int) -> bool:
    before, after = line[:s], line[e:]
    if re.match(r"[\"']?\s*=", after):  # key=value, XML attribute
        return True
    if before.endswith(('"', "'")) and re.match(r"[\"']\s*:", after):  # JSON key
        return True
    return before.endswith(("<", "</"))  # XML tag


def survivors(original: list[str], masked: list[str], allow: set[str]) -> list[str]:
    """Positions ("line L col C", 1-based, in the masked text) of every Unicode word token of 3+
    characters (2+ if not ASCII) with a letter that appears verbatim (case-insensitive) in both
    texts and is not: a field name without a digit, a fixed keyword, allowed, a masker
    placeholder, a timestamp piece, a short id (at most 4 characters with at most one letter) or
    part of a documentation domain or address. Never returns a value. Empty list = nothing
    survived; in doubt a token counts as a survivor (fail closed)."""
    seen = set().union(*(_tokens(line) for line in original)) if original else set()
    allowed = set().union(*(_tokens(a) for a in allow)) if allow else set()
    found = []
    for i, raw in enumerate(masked, 1):
        line = _DOC.sub(lambda d: " " * len(d.group(0)), raw)  # same length: columns hold
        for m in _TOKEN.finditer(line):
            tok = m.group(0).lower()
            if (
                tok in seen
                and not _not_identifier(tok)
                and tok not in allowed
                # a key with a digit can itself be a name ({"acmedc01": ...}, ?acmeuser7=1)
                and not (
                    _field_name(line, m.start(), m.end()) and not any(c.isdigit() for c in tok)
                )
            ):
                found.append(f"line {i} col {m.start() + 1}")
    return found
