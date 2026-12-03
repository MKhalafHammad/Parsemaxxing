"""Per-node connectivity test (design 7.1 "Connectivity test per node", D10).

Steps in order: dns, tcp, tls, auth, capabilities, version, roles, token_expiry. Each step is
`{name, ok, detail, fix}`; the test stops at the first failure of dns, tcp, tls or auth (nothing
after them can run). Read-only REST GETs over the address checked in `net` (pinned), TLS
verified by default, redirects never followed. Details are short words for a person: never an
exception repr, a response body or the token.
"""

import base64
import http.client
import json
import re
import socket
import ssl
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlencode

from parsemaxxing.environments import net, versions

TIMEOUT = 10  # per socket operation
DEADLINE = 30.0  # for a whole check_node or discover (P17-M1: a dripping node cannot hold a thread)
CHUNK = 65536
MAX_BODY = 2_000_000
SLOW = "the node answered too slowly"
EXPIRY_WARN_DAYS = 14
HARD = ("dns", "tcp", "tls", "auth")


class NodeError(Exception):
    """A step that could not complete; `detail` and `fix` are written for a person."""

    def __init__(self, step: str, detail: str, fix: str = ""):
        super().__init__(detail)
        self.step, self.detail, self.fix = step, detail, fix


def _slow() -> NodeError:
    return NodeError("rest", SLOW, "Check the node's load and network, then retry")


def read_body(read1, deadline: float, clock=time.monotonic) -> bytes:
    """Read a response in chunks; NodeError once the deadline passes or the body is too big."""
    chunks, size = [], 0
    while True:
        if clock() > deadline:
            raise _slow()
        chunk = read1(CHUNK)
        if not chunk:
            return b"".join(chunks)
        size += len(chunk)
        if size > MAX_BODY:
            raise NodeError("rest", "the node's answer is too large", "Check the management URL")
        chunks.append(chunk)


def _shutdown(conn: http.client.HTTPConnection) -> None:
    """Watchdog: unblock a read stuck past the deadline (headers drip too)."""
    sock = conn.sock
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS to a checked address, with SNI and certificate checks against the host name."""

    def __init__(self, host: str, ip: str, port: int, ctx: ssl.SSLContext, timeout: float):
        super().__init__(host, port, context=ctx, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class Transport:
    """The network side, replaceable in tests. Every method raises OSError (or ssl.SSLError)
    on failure; none follows a redirect."""

    timeout: float = TIMEOUT
    deadline: float | None = None  # monotonic; set by start()
    clock = staticmethod(time.monotonic)

    def start(self, seconds: float = DEADLINE) -> None:
        """Begin one check or discovery: every later call must finish within `seconds`."""
        self.deadline = self.clock() + seconds

    def remaining(self) -> float:
        """The socket timeout to use now; NodeError once the deadline has passed."""
        if self.deadline is None:
            return self.timeout
        left = self.deadline - self.clock()
        if left <= 0:
            raise _slow()
        return min(self.timeout, left)

    def resolve(self, host: str, port: int) -> list[str]:
        return net.resolve(host, port)

    def tcp(self, ip: str, port: int) -> None:
        socket.create_connection((ip, port), self.remaining()).close()

    def tls(self, ip: str, port: int, host: str, ctx: ssl.SSLContext) -> None:
        with socket.create_connection((ip, port), self.remaining()) as sock:
            ctx.wrap_socket(sock, server_hostname=host).close()

    def get(
        self, ip: str, port: int, host: str, ctx: ssl.SSLContext, path: str, token: str
    ) -> tuple[int, bytes]:
        timeout = self.remaining()
        deadline = self.deadline if self.deadline is not None else self.clock() + DEADLINE
        conn = _PinnedHTTPS(host, ip, port, ctx, timeout)
        watchdog = threading.Timer(max(0.0, deadline - self.clock()), _shutdown, (conn,))
        watchdog.daemon = True
        watchdog.start()
        try:
            conn.request("GET", path, headers={"Authorization": f"Bearer {token}"})
            resp = conn.getresponse()
            return resp.status, read_body(resp.read1, deadline, self.clock)
        except (OSError, http.client.HTTPException):
            if self.clock() >= deadline:
                raise _slow() from None
            raise
        finally:
            watchdog.cancel()
            conn.close()


def tls_context(verify_tls: bool = True, ca_pem: str | None = None) -> ssl.SSLContext:
    """Verified TLS 1.2+ against the node's CA (or the system store); unverified only when the
    admin turned verification off for this node."""
    if not verify_tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # admin-only, audited, shown as a warning (R2)
    else:
        ctx = ssl.create_default_context(cadata=ca_pem) if ca_pem else ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


class Session:
    """Read-only REST GETs to one node over its checked, pinned address."""

    def __init__(self, transport: Transport, host: str, port: int, ip: str, ctx, token: str):
        self._t, self._host, self._port, self._ip, self._ctx = transport, host, port, ip, ctx
        self._token = token

    def __repr__(self) -> str:
        return f"Session({net.normalise(self._host, self._port)})"

    def get(self, endpoint: str) -> tuple[int, dict | None]:
        """(status, JSON body or None). Raises NodeError on network failure or a redirect."""
        path = f"/services/{endpoint}?{urlencode({'output_mode': 'json', 'count': 0})}"
        self._t.remaining()  # NodeError once the deadline has passed
        try:
            status, body = self._t.get(
                self._ip, self._port, self._host, self._ctx, path, self._token
            )
        except (OSError, http.client.HTTPException):
            raise NodeError(
                "rest", "the node stopped answering", "Check the node and retry"
            ) from None
        if 300 <= status < 400:
            raise NodeError(
                "rest",
                "the node answered with a redirect; redirects are refused",
                "Enter the management URL the node itself serves",
            )
        if len(body) > MAX_BODY:
            raise NodeError("rest", "the node's answer is too large", "Check the management URL")
        if status != 200:
            return status, None
        try:
            data = json.loads(body)
        except ValueError:
            return status, None
        return status, data if isinstance(data, dict) else None

    def content(self, endpoint: str) -> list[dict]:
        """The `content` of every entry, or [] if the endpoint is missing or not readable."""
        _, data = self.get(endpoint)
        entries = (data or {}).get("entry") or []
        return [e.get("content") or {} for e in entries if isinstance(e, dict)]

    def entries(self, endpoint: str) -> list[dict]:
        _, data = self.get(endpoint)
        return [e for e in (data or {}).get("entry") or [] if isinstance(e, dict)]


@dataclass
class NodeCheck:
    ok: bool
    steps: list[dict] = field(default_factory=list)
    username: str | None = None
    capabilities: list[str] = field(default_factory=list)
    splunk_version: str | None = None
    roles: list[str] = field(default_factory=list)
    expires_at: datetime | None = None

    def as_json(self) -> dict:
        """For `nodes.last_check` (jsonb)."""
        d = asdict(self)
        d["expires_at"] = self.expires_at.isoformat() if self.expires_at else None
        return d


def _step(name: str, ok: bool, detail: str, fix: str = "") -> dict:
    return {"name": name, "ok": ok, "detail": detail, "fix": fix}


def _tls_failure(e: ssl.SSLError) -> tuple[str, str]:
    if isinstance(e, ssl.SSLCertVerificationError):
        if getattr(e, "verify_code", None) == 62:  # X509_V_ERR_HOSTNAME_MISMATCH
            return (
                "the certificate does not match the host name",
                "Use the host name the certificate was issued for",
            )
        return (
            "the certificate is not trusted",
            "Add the node's CA certificate, or use a certificate from a trusted CA",
        )
    return "the TLS handshake failed", "Check that the port serves Splunk's management HTTPS"


def connect(
    url: str, token: str, verify_tls: bool, ca_pem: str | None, transport: Transport, steps: list
) -> Session | None:
    """Run the hard steps (dns, tcp, tls, auth's transport part), appending each to `steps`;
    a Session on success, None after the failed step."""
    try:
        host, port = net.split_url(url)
        ip = net.safe_addresses(host, port, transport.resolve)[0]
    except net.UnsafeUrl as e:
        steps.append(_step("dns", False, str(e), "Enter the node's https management URL"))
        return None
    steps.append(_step("dns", True, "the name resolves to an allowed address"))
    try:
        transport.tcp(ip, port)
    except OSError:
        steps.append(
            _step(
                "tcp",
                False,
                f"no connection to port {port}",
                "Check the port, firewalls and that splunkd is running",
            )
        )
        return None
    steps.append(_step("tcp", True, f"port {port} is open"))
    try:
        ctx = tls_context(verify_tls, ca_pem)
    except (ssl.SSLError, ValueError):
        steps.append(
            _step(
                "tls",
                False,
                "the CA certificate is not valid PEM",
                "Upload the CA certificate in PEM format",
            )
        )
        return None
    try:
        transport.tls(ip, port, host, ctx)
    except ssl.SSLError as e:
        steps.append(_step("tls", False, *_tls_failure(e)))
        return None
    except OSError:
        steps.append(
            _step(
                "tls",
                False,
                "the TLS handshake failed",
                "Check that the port serves Splunk's management HTTPS",
            )
        )
        return None
    steps.append(
        _step(
            "tls",
            True,
            "certificate verified"
            if verify_tls
            else "connected; certificate NOT verified (verification is off for this node)",
        )
    )
    return Session(transport, host, port, ip, ctx, token)


NAME = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def _names(values: object) -> list[str]:
    """Capability or role names from the node: plain names only, at most 200 (P17-L3)."""
    if not isinstance(values, list):
        return []
    return sorted({v for v in values if isinstance(v, str) and NAME.fullmatch(v)})[:200]


def _jwt_exp(token: str) -> datetime | None:
    """A Splunk token's `exp`, read for display only (the signature is not checked)."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        return datetime.fromtimestamp(int(payload["exp"]), UTC)
    except (ValueError, TypeError, KeyError, OverflowError, OSError):
        return None


def check_node(
    url: str,
    token: str,
    verify_tls: bool = True,
    ca_pem: str | None = None,
    needs: set[str] | frozenset[str] = frozenset(),
    transport: Transport | None = None,
    now: datetime | None = None,
) -> NodeCheck:
    """Test one node with one token. Never raises for a network or Splunk problem; the result
    carries the failed step."""
    transport = transport or Transport()
    transport.start()
    result = NodeCheck(ok=False)
    steps = result.steps
    stage = "dns"
    try:
        session = connect(url, token, verify_tls, ca_pem, transport, steps)
        if session is None:
            return result
        stage = "auth"
        status, data = session.get("authentication/current-context")
        if status in (401, 403) or not data:
            steps.append(
                _step(
                    "auth",
                    False,
                    "the token was refused"
                    if status in (401, 403)
                    else f"unexpected answer (HTTP {status})",
                    "Check the token, its expiry and that token auth is on",
                )
            )
            return result
        ctx = ((data.get("entry") or [{}])[0] or {}).get("content") or {}
        result.username = str(ctx.get("username") or "")[:100] or None
        result.capabilities = _names(ctx.get("capabilities"))
        steps.append(_step("auth", True, f"signed in as {result.username or 'unknown user'}"))

        stage = "version"
        missing = sorted(set(needs) - set(result.capabilities))
        steps.append(
            _step(
                "capabilities",
                not missing,
                f"missing: {', '.join(missing)}" if missing else "all needed capabilities held",
                "Re-create the role from the generated role script" if missing else "",
            )
        )

        info = (session.content("server/info") or [{}])[0]
        version = str(info.get("version") or "")
        result.splunk_version = ".".join(map(str, versions.parse(version))) or None
        problem = versions.unsupported(version)
        steps.append(
            _step(
                "version",
                problem is None,
                problem or f"Splunk Enterprise {result.splunk_version}",
                "Upgrade the node to Splunk Enterprise 10.2 or later" if problem else "",
            )
        )

        role_rows = session.content("server/roles")
        roles = (
            (role_rows[0].get("role_list") if role_rows else None) or info.get("server_roles") or []
        )
        result.roles = _names(roles)
        steps.append(
            _step(
                "roles",
                bool(result.roles),
                ", ".join(result.roles) if result.roles else "server roles not readable",
                "" if result.roles else "Grant the read role access to server/roles",
            )
        )
    except NodeError as e:
        steps.append(_step(stage, False, e.detail, e.fix))
        return result

    result.expires_at = _jwt_exp(token)
    now = now or datetime.now(UTC)
    if result.expires_at is None:
        steps.append(_step("token_expiry", True, "expiry unknown (not a Splunk JWT token)"))
    elif result.expires_at <= now:
        steps.append(_step("token_expiry", False, "the token has expired", "Create a new token"))
    else:
        days = (result.expires_at - now).days
        steps.append(
            _step(
                "token_expiry",
                True,
                f"expires in {days} days",
                "Create a new token soon" if days < EXPIRY_WARN_DAYS else "",
            )
        )
    result.ok = all(s["ok"] for s in steps)
    return result
