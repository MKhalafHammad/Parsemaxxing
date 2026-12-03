"""Management URL checks (SSRF, threat T18.3/T18.4): https only, safe addresses only.

Private ranges are allowed (Splunk lives there); loopback, link-local (169.254/16, fe80::/10,
the cloud metadata address), unspecified, multicast and reserved addresses are refused, both as
literals and as what a name resolves to. Callers connect to the address checked here (pinned),
so a second DNS answer cannot swap it. Nothing in this package follows a redirect.
"""

import ipaddress
import re
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

DEFAULT_PORT = 8089
# A DNS name: letter-digit-hyphen labels and a top label that is not all digits, so numeric
# forms such as 2130706433, 0x7f.1 or 127.1 never reach the resolver as "names".
HOSTNAME = re.compile(
    r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z]([a-z0-9-]{0,61}[a-z0-9])?"
)

Resolver = Callable[[str, int], list[str]]


class UnsafeUrl(ValueError):
    """A management URL or address Parsemaxxing refuses; the message is written for a person."""


def resolve(host: str, port: int) -> list[str]:
    """Every address a name resolves to (TCP)."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def split_url(url: str) -> tuple[str, int]:
    """(host, port) of a management URL, checked for shape only (no DNS)."""
    try:
        parts = urlsplit((url or "").strip())
        port = DEFAULT_PORT if parts.port is None else parts.port
    except ValueError:
        raise UnsafeUrl("not a valid URL") from None
    if not 0 < port < 65536:
        raise UnsafeUrl("not a valid port")
    if parts.scheme.lower() != "https":
        raise UnsafeUrl("the management URL must use https")
    if "@" in parts.netloc:
        raise UnsafeUrl("the URL must not contain a user name or password")
    if parts.query or parts.fragment or parts.path not in ("", "/"):
        raise UnsafeUrl("the URL must be only https://host:port")
    host = (parts.hostname or "").lower()
    if not host or "%" in host:
        raise UnsafeUrl("the URL has no usable host name")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not HOSTNAME.fullmatch(host):
            raise UnsafeUrl("the host is neither a DNS name nor a plain IP address") from None
    else:
        check_address(host)
    return host, port


# Cloud metadata and special-purpose ranges that ipaddress does not flag (P17-L1).
BLOCKED = tuple(
    ipaddress.ip_network(n)
    for n in ("fd00:ec2::254/128", "100.100.100.200/32", "192.0.0.0/24", "198.18.0.0/15")
)


def _refused(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address):
        embedded = [addr.ipv4_mapped, addr.sixtofour, *(addr.teredo or ())]
        if any(e is not None and _refused(e) for e in embedded):
            return True
    return (
        addr.is_loopback
        or addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_reserved
        or (addr.version == 4 and addr.packed[0] == 0)  # 0.0.0.0/8 reaches this host on Linux
        or any(addr.version == n.version and addr in n for n in BLOCKED)
    )


def check_address(ip: str) -> str:
    """Refuse an address no management URL may point at; return it unchanged otherwise."""
    if _refused(ipaddress.ip_address(ip.split("%", 1)[0])):
        raise UnsafeUrl(
            "this address is not allowed for a Splunk node (loopback, link-local or reserved)"
        )
    return ip


def safe_addresses(host: str, port: int, resolver: Resolver = resolve) -> list[str]:
    """The checked addresses for a host; fails closed if any answer is unsafe."""
    try:
        addrs = [str(ipaddress.ip_address(host))]
    except ValueError:
        try:
            addrs = resolver(host, port)
        except OSError:
            raise UnsafeUrl("the host name does not resolve") from None
    if not addrs:
        raise UnsafeUrl("the host name does not resolve")
    for ip in addrs:
        check_address(ip)
    return addrs


def normalise(host: str, port: int) -> str:
    return f"https://[{host}]:{port}" if ":" in host else f"https://{host}:{port}"


def check_url(url: str, resolver: Resolver = resolve) -> str:
    """The normalised https management URL, or UnsafeUrl."""
    host, port = split_url(url)
    safe_addresses(host, port, resolver)
    return normalise(host, port)
