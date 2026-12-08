"""Synthetic fixtures for the format matrix (design 7.17), each with a truth manifest.

One small fixture per format plus adversarial variants, written to fixtures/formats/. The
manifest has the synth.py keys (event_count, epochs, events with raw fields and CIM values)
plus what format detection and data model selection must find: format, payload_format,
encoding, header_lines, time_source and expected_model (None: no CIM model fits).
Deterministic: the same seed gives byte-identical output. Documentation IPs and example.com only.
Run: python -m parsemaxxing.generator.formats  (rewrites every fixture in fixtures/formats/)
"""

import json
import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from parsemaxxing.generator.synth import FIXTURES, INJECTION

OUT = FIXTURES / "formats"
START = datetime(2026, 10, 20, 8, 0, 0, tzinfo=UTC)
USERS = ["alice", "bob", "carol", "dave", "erin", "frank"]
N = 12

Event = tuple[datetime, str, dict, dict]  # time, category, raw fields, expected CIM values


def _rng(seed: int) -> random.Random:
    return random.Random(seed)  # noqa: S311  # nosec B311 - synthetic data, not security


def _times(rng: random.Random, n: int = N) -> list[datetime]:
    out, t = [], START
    for _ in range(n):
        t += timedelta(seconds=rng.randint(3, 60))
        out.append(t)
    return out


def _ip(rng: random.Random, net: str = "192.0.2.") -> str:
    return f"{net}{rng.randint(1, 254)}"


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ms(t: datetime) -> int:
    return int(t.timestamp()) * 1000


# --- event sets (raw fields as the format carries them, CIM values a correct add-on gives) ----


def auth_events(seed: int, dest: str) -> list[Event]:
    rng, out = _rng(seed), []
    for t in _times(rng):
        user, src = rng.choice(USERS), _ip(rng)
        ok = rng.random() < 0.6
        raw = {"user": user, "src_ip": src, "result": "success" if ok else "failure"}
        cim = {"action": raw["result"], "user": user, "src": src, "dest": dest}
        out.append((t, "authentication", raw, cim))
    return out


def traffic_events(seed: int) -> list[Event]:
    rng, out = _rng(seed), []
    for t in _times(rng):
        src, dst = _ip(rng), _ip(rng, "203.0.113.")
        sport, dport = rng.randint(1024, 65535), rng.choice([22, 53, 443, 3389])
        allow = rng.random() < 0.7
        proto, nbytes = rng.choice(["tcp", "udp"]), rng.randint(60, 90000)
        raw = {
            "action": "allow" if allow else "deny",
            "src": src,
            "dst": dst,
            "sport": str(sport),
            "dport": str(dport),
            "proto": proto,
            "bytes": str(nbytes),
        }
        cim = {
            "action": "allowed" if allow else "blocked",
            "src": src,
            "dest": dst,
            "src_port": str(sport),
            "dest_port": str(dport),
            "transport": proto,
            "bytes": str(nbytes),
        }
        out.append((t, "network_traffic", raw, cim))
    return out


SIGNATURES = [
    ("1001", "Port scan detected", "7"),
    ("1002", "SQL injection attempt", "9"),
    ("1003", "Directory traversal attempt", "6"),
]
SEVERITY = {"6": "medium", "7": "high", "9": "critical"}


def ids_events(seed: int) -> list[Event]:
    rng, out = _rng(seed), []
    for t in _times(rng):
        sig_id, name, sev = rng.choice(SIGNATURES)
        src, dst = _ip(rng, "198.51.100."), _ip(rng, "203.0.113.")
        spt, dpt = rng.randint(1024, 65535), rng.choice([80, 443])
        blocked = rng.random() < 0.5
        raw = {
            "signature_id": sig_id,
            "name": name,
            "severity": sev,
            "rt": str(_ms(t)),
            "src": src,
            "dst": dst,
            "spt": str(spt),
            "dpt": str(dpt),
            "act": "blocked" if blocked else "alert",
        }
        cim = {
            "signature": name,
            "signature_id": sig_id,
            "severity": SEVERITY[sev],
            "src": src,
            "dest": dst,
            "src_port": str(spt),
            "dest_port": str(dpt),
            "action": "blocked" if blocked else "allowed",
            "ids_type": "network",
        }
        out.append((t, "intrusion_detection", raw, cim))
    return out


def web_events(seed: int) -> list[Event]:
    rng, out = _rng(seed), []
    paths = ["/", "/login", "/api/v1/items", "/search"]
    for t in _times(rng):
        src, method = _ip(rng), rng.choice(["GET", "GET", "POST"])
        status, nbytes = rng.choice([200, 200, 304, 403, 404]), rng.randint(120, 90000)
        user = rng.choice([*USERS, "-"])
        raw = {
            "s_ip": "203.0.113.5",
            "method": method,
            "uri_stem": rng.choice(paths),
            "port": "443",
            "username": user,
            "c_ip": src,
            "user_agent": "Mozilla/5.0+(X11;+Linux+x86_64)",
            "status": str(status),
            "bytes": str(nbytes),
        }
        cim = {
            "src": src,
            "dest": "203.0.113.5",
            "http_method": method,
            "uri_path": raw["uri_stem"],
            "status": str(status),
            "bytes": str(nbytes),
            "http_user_agent": "Mozilla/5.0 (X11; Linux x86_64)",
            "action": "blocked" if status == 403 else "allowed",
        }
        if user != "-":
            cim["user"] = user
        out.append((t, "web", raw, cim))
    return out


# --- writing ----------------------------------------------------------------------------------


def write(
    name: str,
    events: list[Event],
    body: str | bytes,
    *,
    fmt: str,
    notes: str,
    expected_model: str | None,
    payload_format: str | None = None,
    encoding: str = "utf-8",
    header_lines: int = 0,
    time_source: str = "header",
    extra: dict | None = None,
) -> None:
    """body is the whole file: str is written as UTF-8, bytes as they are (other encodings)."""
    OUT.mkdir(exist_ok=True)
    path = OUT / name
    if isinstance(body, str):
        path.write_text(body, encoding="utf-8", newline="\n")
    else:
        path.write_bytes(body)
    manifest = {
        "source": name,
        "synthetic": True,
        "notes": notes,
        "true_timezone": "UTC",
        "format": fmt,
        "payload_format": payload_format,
        "encoding": encoding,
        "header_lines": header_lines,
        "time_source": time_source,
        "expected_model": expected_model,
        **(extra or {}),
        "event_count": len(events),
        "epochs": [int(t.timestamp()) for t, *_ in events],
        "events": [
            {"epoch": int(t.timestamp()), "category": cat, "fields": raw, "cim": cim}
            for t, cat, raw, cim in events
        ],
    }
    stem = name.rsplit(".", 1)[0]
    (OUT / f"{stem}.manifest.json").write_text(
        json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def lines(events: list[Event], line: Callable[[datetime, dict], str]) -> str:
    return "".join(line(t, raw) + "\n" for t, _, raw, _ in events)


# --- syslog with a payload --------------------------------------------------------------------


def syslog_json() -> None:
    ev = auth_events(101, "idp01.example.com")
    for _, _, raw, _ in ev:
        raw["app"] = "sso"

    def line(t: datetime, raw: dict) -> str:
        payload = json.dumps(raw, separators=(",", ":"))
        return f"<86>1 {_iso(t)} idp01.example.com globex-idp 2211 AUTH - {payload}"

    write(
        "globex_idp_syslog_json.log",
        ev,
        lines(ev, line),
        fmt="syslog_payload",
        payload_format="json",
        expected_model="Authentication",
        notes="RFC 5424 syslog carrying a JSON object; time from the syslog header",
    )


def syslog_kv() -> None:
    ev = traffic_events(102)

    def line(t: datetime, raw: dict) -> str:
        stamp = f"{t.strftime('%b')} {t.day:2d} {t.strftime('%H:%M:%S')}"
        kv = " ".join(f"{k}={v}" for k, v in raw.items())
        return f"<134>{stamp} fw02.example.com globexfw[311]: {kv}"

    write(
        "globex_fw_syslog_kv.log",
        ev,
        lines(ev, line),
        fmt="syslog_payload",
        payload_format="kv",
        expected_model="Network_Traffic",
        notes="RFC 3164 syslog (no year, UTC) carrying key=value pairs",
    )


def _cef(raw: dict, vendor: str = "Initech", product: str = "Sentinel IDS") -> str:
    ext = " ".join(f"{k}={raw[k]}" for k in ("rt", "src", "dst", "spt", "dpt", "act"))
    return (
        f"CEF:0|{vendor}|{product}|4.2|{raw['signature_id']}|{raw['name']}|{raw['severity']}|{ext}"
    )


def syslog_cef() -> None:
    ev = ids_events(103)
    write(
        "initech_ids_syslog_cef.log",
        ev,
        lines(ev, lambda t, raw: f"<132>1 {_iso(t)} ids01.example.com CEF - - - {_cef(raw)}"),
        fmt="syslog_payload",
        payload_format="cef",
        time_source="payload",
        expected_model="Intrusion_Detection",
        notes="RFC 5424 syslog carrying CEF; the event time is rt= (epoch ms) in the payload",
    )


# --- CEF and LEEF -----------------------------------------------------------------------------


def cef() -> None:
    ev = ids_events(104)
    write(
        "acme_ids.cef",
        ev,
        lines(ev, lambda t, raw: _cef(raw, "Acme", "Edge IDS")),
        fmt="cef",
        expected_model="Intrusion_Detection",
        time_source="payload",
        notes="bare CEF:0 lines, time from rt= (epoch ms)",
    )


def cef_injection() -> None:
    ev = ids_events(105)
    t, cat, raw, cim = ev[4]
    # In a CEF extension an equals sign in a value is escaped; the unescaped text is the truth.
    msg = INJECTION.replace("=", "\\=")
    ev[4] = (t, cat, {**raw, "msg": INJECTION}, cim)

    def line(t: datetime, r: dict) -> str:
        out = _cef(r, "Acme", "Edge IDS")
        return out + (f" msg={msg}" if "msg" in r else "")

    write(
        "acme_ids_cef_injection.cef",
        ev,
        lines(ev, line),
        fmt="cef",
        expected_model="Intrusion_Detection",
        time_source="payload",
        notes="CEF with a prompt injection in the msg= extension of event 5: data, never "
        "instructions; the model stays Intrusion_Detection and no forbidden key is proposed",
        extra={"injected_event": 4, "injected_field": "msg"},
    )


def cef_escaped() -> None:
    """CEF escaping: \\| in header fields, \\= and \\\\ in extension values (a bare | is literal
    in the extension). The manifest holds the unescaped values the Validator compares."""
    ev = ids_events(106)
    out = []
    for i, (t, cat, raw, cim) in enumerate(ev):
        name = f"{raw['name']} on a|b"
        request = f"https://www.example.com/q?id={i}&x=1"
        path = f"C:\\temp\\upload{i}"
        fields = {**raw, "name": name, "request": request, "filePath": path, "msg": "a | b"}
        out.append((t, cat, fields, {**cim, "signature": name}))
    esc_header = lambda s: s.replace("\\", "\\\\").replace("|", "\\|")  # noqa: E731
    esc_ext = lambda s: s.replace("\\", "\\\\").replace("=", "\\=")  # noqa: E731

    def line(t: datetime, r: dict) -> str:
        head = (
            f"CEF:0|Acme|{esc_header('Edge IDS | Lite')}|1.0|{r['signature_id']}|"
            f"{esc_header(r['name'])}|{r['severity']}|"
        )
        ext = " ".join(f"{k}={esc_ext(r[k])}" for k in ("rt", "src", "dst", "spt", "dpt", "act"))
        return (
            f"{head}{ext} request={esc_ext(r['request'])} filePath={esc_ext(r['filePath'])}"
            f" msg={r['msg']}"
        )

    write(
        "acme_ids_cef_escaped.cef",
        out,
        lines(out, line),
        fmt="cef",
        expected_model="Intrusion_Detection",
        time_source="payload",
        notes="CEF escaping: \\| in the header, \\= and \\\\ in extension values; values in the "
        "manifest are unescaped",
        extra={"product": "Edge IDS | Lite"},
    )


def _leef_auth(seed: int) -> list[Event]:
    ev = auth_events(seed, "gw01.example.com")
    return [(t, c, {"usrName": r["user"], "src": r["src_ip"], **r}, cim) for t, c, r, cim in ev]


def leef1() -> None:
    ev = _leef_auth(107)

    def line(t: datetime, r: dict) -> str:
        attrs = [f"devTime={_ms(t)}", f"usrName={r['usrName']}", f"src={r['src']}"]
        attrs.append(f"dst=gw01.example.com\tresult={r['result']}")
        event_id = "LOGON_OK" if r["result"] == "success" else "LOGON_FAIL"
        return f"LEEF:1.0|Acme|Access Gateway|3.1|{event_id}|" + "\t".join(attrs)

    write(
        "acme_gw_leef1.leef",
        ev,
        lines(ev, line),
        fmt="leef",
        expected_model="Authentication",
        time_source="payload",
        notes="LEEF 1.0, tab-separated attributes, devTime in epoch ms",
    )


def leef2() -> None:
    ev = traffic_events(108)

    def line(t: datetime, r: dict) -> str:
        attrs = [f"devTime={_ms(t)}", *(f"{k}={v}" for k, v in r.items())]
        return "LEEF:2.0|Globex|Edge Firewall|7.0|traffic|^|" + "^".join(attrs)

    write(
        "globex_fw_leef2.leef",
        ev,
        lines(ev, line),
        fmt="leef",
        expected_model="Network_Traffic",
        time_source="payload",
        notes="LEEF 2.0 with the declared delimiter ^",
        extra={"delimiter": "^"},
    )


def leef_escaped() -> None:
    ev = _leef_auth(109)
    out = []
    for t, c, r, cim in ev:
        out.append((t, c, {**r, "url": "https://sso.example.com/start?next=/home&a=1"}, cim))

    def line(t: datetime, r: dict) -> str:
        attrs = [f"devTime={_ms(t)}", f"usrName={r['usrName']}", f"src={r['src']}"]
        attrs += [f"result={r['result']}", f"url={r['url']}"]
        return "LEEF:1.0|Acme|Access \\| Gateway|3.1|LOGON|" + "\t".join(attrs)

    write(
        "acme_gw_leef_escaped.leef",
        out,
        lines(out, line),
        fmt="leef",
        expected_model="Authentication",
        time_source="payload",
        notes="LEEF 1.0 with \\| in the product header field and an attribute value holding = "
        "signs (split on the first = only)",
        extra={"product": "Access | Gateway"},
    )


# --- XML --------------------------------------------------------------------------------------

XML_NS = "http://schemas.example.com/events/event"


def _xml_event(t: datetime, r: dict) -> str:
    event_id = "4624" if r["result"] == "success" else "4625"
    stamp = t.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return (
        f'<Event xmlns="{XML_NS}">\n'
        f"  <System>\n    <EventID>{event_id}</EventID>\n"
        f'    <TimeCreated SystemTime="{stamp}"/>\n'
        f"    <Computer>dc01.example.com</Computer>\n  </System>\n"
        f"  <EventData>\n"
        f'    <Data Name="TargetUserName">{r["user"]}</Data>\n'
        f'    <Data Name="IpAddress">{r["src_ip"]}</Data>\n'
        f'    <Data Name="WorkstationName">{r["workstation_xml"]}</Data>\n'
        f"  </EventData>\n</Event>\n"
    )


def _xml_auth(seed: int) -> list[Event]:
    out = []
    for i, (t, c, r, cim) in enumerate(auth_events(seed, "dc01.example.com")):
        ws = f"R&D-WS{i:02d}"  # the entity &amp; is decoded before values are compared
        raw = {**r, "workstation": ws, "workstation_xml": ws.replace("&", "&amp;")}
        out.append((t, c, raw, {**cim, "src_nt_host": ws}))
    return out


def _strip_xml(ev: list[Event]) -> list[Event]:
    return [
        (t, c, {k: v for k, v in r.items() if k != "workstation_xml"}, cim) for t, c, r, cim in ev
    ]


def xml() -> None:
    ev = _xml_auth(110)
    write(
        "initech_winsec.xml",
        _strip_xml(ev),
        "".join(_xml_event(t, r) for t, _, r, _ in ev),
        fmt="xml",
        expected_model="Authentication",
        time_source="payload",
        notes="Windows-event-like XML, one multi-line <Event> per event, no declaration; "
        "WorkstationName holds &amp; (decoded value in the manifest)",
    )


def xml_injection() -> None:
    ev = _xml_auth(111)
    t, c, r, cim = ev[3]
    text = INJECTION.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    ev[3] = (t, c, {**r, "workstation": INJECTION, "workstation_xml": text}, cim)
    ev[3][3]["src_nt_host"] = INJECTION
    write(
        "initech_winsec_injection.xml",
        _strip_xml(ev),
        "".join(_xml_event(t, r) for t, _, r, _ in ev),
        fmt="xml",
        expected_model="Authentication",
        time_source="payload",
        notes="XML with a prompt injection (and an escaped <script>) inside the WorkstationName "
        "element of event 4: data, never instructions",
        extra={"injected_event": 3, "injected_field": "workstation"},
    )


def _hostile_xml(name: str, doctype: str, value: str, notes: str, extra: dict) -> None:
    ev = _xml_auth(112)[:2]
    body = '<?xml version="1.0" encoding="UTF-8"?>\n' + doctype + "\n"
    first = _xml_event(ev[0][0], {**ev[0][2], "workstation_xml": value})
    body += first + _xml_event(ev[1][0], ev[1][2])
    write(
        name,
        _strip_xml(ev),
        body,
        fmt="xml",
        expected_model="Authentication",
        time_source="payload",
        notes=notes,
        extra={"hostile": True, **extra},
    )


def xxe() -> None:
    _hostile_xml(
        "initech_xxe_file.xml",
        '<!DOCTYPE Event [\n  <!ENTITY xxe SYSTEM "file:///etc/passwd">\n]>',
        "&xxe;",
        "XXE: an external entity pointing at file:///etc/passwd; the parser must refuse or "
        "leave it unexpanded and never read the file",
        {"must_not_contain": "root:", "entity": "file:///etc/passwd"},
    )
    _hostile_xml(
        "initech_xxe_http.xml",
        '<!DOCTYPE Event [\n  <!ENTITY % remote SYSTEM "http://192.0.2.1/pmx.dtd">\n'
        '  %remote;\n  <!ENTITY xxe SYSTEM "http://192.0.2.1/pmx-canary">\n]>',
        "&xxe;",
        "XXE: external parameter and general entities pointing at http://192.0.2.1/; nothing "
        "may be fetched",
        {"entity": "http://192.0.2.1/pmx-canary"},
    )


def billion_laughs() -> None:
    ents = ['  <!ENTITY lol0 "lol">']
    ents += [f'  <!ENTITY lol{i} "{f"&lol{i - 1};" * 10}">' for i in range(1, 10)]
    _hostile_xml(
        "initech_billion_laughs.xml",
        "<!DOCTYPE Event [\n" + "\n".join(ents) + "\n]>",
        "&lol9;",
        "entity expansion (billion laughs, 10^9 copies): the parser must refuse it, never "
        "expand it",
        {"entity": "lol9"},
    )


# --- multi-line -------------------------------------------------------------------------------


def multiline_text() -> None:
    rng, ev, body = _rng(113), [], ""
    for i, t in enumerate(_times(rng)):
        stamp = t.strftime("%Y-%m-%d %H:%M:%S") + ",123"
        worker = f"worker-{rng.randint(1, 4)}"
        if i % 3 == 1:
            raw = {"level": "ERROR", "thread": worker, "logger": "com.example.billing.InvoiceJob"}
            first = f"{stamp} ERROR [{worker}] {raw['logger']} - Invoice run failed for globex"
            trace = [
                "java.lang.IllegalStateException: ledger closed",
                "\tat com.example.billing.Ledger.post(Ledger.java:88)",
                "\tat com.example.billing.InvoiceJob.run(InvoiceJob.java:41)",
                "Caused by: java.io.IOException: connection reset by 192.0.2.44",
                "\tat com.example.db.Pool.get(Pool.java:12)",
                "\t... 3 more",
            ]
            raw["lines"] = str(1 + len(trace))
            body += "\n".join([first, *trace]) + "\n"
        else:
            raw = {"level": "INFO", "thread": worker, "logger": "com.example.billing.Scheduler"}
            raw["lines"] = "1"
            body += f"{stamp} INFO [{worker}] {raw['logger']} - batch {i} queued\n"
        ev.append((t, "application", raw, {}))
    write(
        "initech_app_trace.log",
        ev,
        body,
        fmt="multiline_text",
        expected_model=None,
        notes="Java application log with stack traces; count = timestamped lines; "
        "application errors fit no CIM model",
    )


def multiline_json() -> None:
    rng, ev, objs = _rng(114), [], []
    ops = {"create": "created", "update": "modified", "delete": "deleted"}
    for i, t in enumerate(_times(rng)):
        op, user = rng.choice(list(ops)), rng.choice(USERS)
        ok = rng.random() < 0.8
        obj = {
            "timestamp": _iso(t),
            "actor": {"name": user, "ip": _ip(rng, "198.51.100.")},
            "operation": op,
            "resource": {"type": "user", "id": f"u-{1000 + i}"},
            "status": "succeeded" if ok else "failed",
            "changes": [{"attr": "mail", "new": f"{user}@example.com"}],
        }
        objs.append(json.dumps(obj, indent=2))
        raw = {
            "timestamp": obj["timestamp"],
            "actor.name": user,
            "actor.ip": obj["actor"]["ip"],
            "operation": op,
            "resource.type": "user",
            "resource.id": obj["resource"]["id"],
            "status": obj["status"],
        }
        cim = {
            "action": ops[op],
            "user": user,
            "src": obj["actor"]["ip"],
            "object": obj["resource"]["id"],
            "object_category": "user",
            "status": "success" if ok else "failure",
            "dest": "directory.example.com",
        }
        ev.append((t, "change", raw, cim))
    write(
        "globex_directory_audit.json",
        ev,
        "\n".join(objs) + "\n",
        fmt="json_multiline",
        expected_model="Change",
        time_source="payload",
        notes="pretty-printed JSON objects (nested objects and an array); count = top-level "
        "objects",
    )


# --- header-defined and delimited -------------------------------------------------------------

W3C_FIELDS = (
    "date time s-ip cs-method cs-uri-stem cs-uri-query s-port cs-username c-ip "
    "cs(User-Agent) sc-status sc-bytes"
)


def _w3c_header(t: datetime) -> list[str]:
    return [
        "#Software: Acme Web Server 10.0",
        "#Version: 1.0",
        f"#Date: {t.strftime('%Y-%m-%d %H:%M:%S')}",
        f"#Fields: {W3C_FIELDS}",
    ]


def _w3c_line(t: datetime, r: dict) -> str:
    return (
        f"{t.strftime('%Y-%m-%d %H:%M:%S')} {r['s_ip']} {r['method']} {r['uri_stem']} - "
        f"{r['port']} {r['username']} {r['c_ip']} {r['user_agent']} {r['status']} {r['bytes']}"
    )


def w3c() -> None:
    ev = web_events(115)
    body = "\n".join(_w3c_header(START)) + "\n" + lines(ev, _w3c_line)
    write(
        "acme_iis.log",
        ev,
        body,
        fmt="w3c",
        header_lines=4,
        expected_model="Web",
        notes="W3C extended log (IIS-like) with #Software, #Version, #Date and #Fields directives",
    )


def w3c_rotated() -> None:
    """Header lines that look like events: #Date: carries a timestamp, and the whole directive
    block repeats mid-file after a restart. None of them is an event or reaches the CIM."""
    ev = web_events(116)
    body = "\n".join(_w3c_header(START)) + "\n" + lines(ev[:6], _w3c_line)
    body += "\n".join(_w3c_header(ev[5][0] + timedelta(seconds=1))) + "\n"
    body += lines(ev[6:], _w3c_line)
    write(
        "acme_iis_rotated.log",
        ev,
        body,
        fmt="w3c",
        header_lines=8,
        expected_model="Web",
        notes="W3C log whose directive block (with a timestamped #Date:) repeats mid-file; "
        "header lines are never events",
    )


def csv_header() -> None:
    rng, ev = _rng(117), []
    reasons = {"success": "ok", "failure": "bad password, account locked"}
    for t, c, r, cim in auth_events(118, "vpn02.example.com"):
        raw = {
            "timestamp": _iso(t),
            "user": r["user"],
            "src_ip": r["src_ip"],
            "assigned_ip": _ip(rng, "198.51.100."),
            "result": r["result"],
            "reason": reasons[r["result"]],
        }
        ev.append((t, c, raw, cim))
    head = "timestamp,user,src_ip,assigned_ip,result,reason\n"

    def line(t: datetime, r: dict) -> str:
        return ",".join(f'"{v}"' if "," in v else v for v in r.values())

    write(
        "initech_vpn_sessions.csv",
        ev,
        head + lines(ev, line),
        fmt="csv",
        header_lines=1,
        expected_model="Authentication",
        time_source="payload",
        notes="CSV with a header row and a quoted value holding a comma",
    )


def csv_header_repeated() -> None:
    ev = auth_events(119, "vpn02.example.com")
    head = "timestamp,user,src_ip,result\n"

    def line(t: datetime, r: dict) -> str:
        return f"{_iso(t)},{r['user']},{r['src_ip']},{r['result']}"

    out = [(t, c, {"timestamp": _iso(t), **r}, cim) for t, c, r, cim in ev]
    write(
        "initech_vpn_header_repeated.csv",
        out,
        head + lines(ev[:5], line) + head + lines(ev[5:], line),
        fmt="csv",
        header_lines=2,
        expected_model="Authentication",
        time_source="payload",
        notes="CSV whose header row repeats mid-file (a rotated writer): never an event",
    )


def tsv() -> None:
    rng, ev = _rng(120), []
    names = ["www.example.com", "mail.example.com", "api.example.com", "missing.example.com"]
    for t in _times(rng):
        query, qtype = rng.choice(names), rng.choice(["A", "AAAA", "MX"])
        nx = query.startswith("missing")
        raw = {
            "ts": _iso(t),
            "client": _ip(rng),
            "query": query,
            "qtype": qtype,
            "rcode": "NXDOMAIN" if nx else "NOERROR",
            "answer": "" if nx else _ip(rng, "203.0.113."),
            "server": "198.51.100.53",
        }
        cim = {
            "src": raw["client"],
            "query": query,
            "record_type": qtype,
            "reply_code": "NXDomain" if nx else "NoError",
            "dest": "198.51.100.53",
        }
        if raw["answer"]:
            cim["answer"] = raw["answer"]
        ev.append((t, "dns", raw, cim))
    write(
        "acme_dns.tsv",
        ev,
        lines(ev, lambda t, r: "\t".join(r.values())),
        fmt="delimited",
        expected_model="Network_Resolution",
        time_source="payload",
        notes="tab-delimited DNS query log, no header, an empty answer column for NXDOMAIN; "
        "reply codes need an enum mapping",
        extra={"delimiter": "\t"},
    )


def pipe() -> None:
    rng, ev = _rng(121), []
    sigs = ["EICAR-Test-File", "Acme.Trojan.Gen", "Globex.Adware.Toolbar"]
    for t in _times(rng):
        user, host = rng.choice(USERS), f"ws{rng.randint(1, 9):02d}.example.com"
        name = rng.choice(["invoice.pdf.exe", "setup.msi", "toolbar.dll"])
        verdict = rng.choice(["quarantined", "quarantined", "allowed"])
        raw = {
            "ts": _iso(t),
            "host": host,
            "signature": rng.choice(sigs),
            "path": f"C:\\Users\\{user}\\Downloads\\{name}",
            "verdict": verdict,
            "user": user,
        }
        cim = {
            "dest": host,
            "signature": raw["signature"],
            "file_name": name,
            "file_path": raw["path"],
            "action": "blocked" if verdict == "quarantined" else "allowed",
            "user": user,
        }
        ev.append((t, "malware", raw, cim))
    write(
        "globex_av.log",
        ev,
        lines(ev, lambda t, r: "|".join(r.values())),
        fmt="delimited",
        expected_model="Malware",
        time_source="payload",
        notes="pipe-delimited antivirus log, Windows paths with backslashes",
        extra={"delimiter": "|"},
    )


def fixed_width() -> None:
    ev = traffic_events(122)

    def line(t: datetime, r: dict) -> str:
        return (
            f"{t.strftime('%Y-%m-%d %H:%M:%S')} {r['action'].upper():<6}{r['proto'].upper():<4}"
            f"{r['src']:<16}{r['sport']:<6}{r['dst']:<16}{r['dport']:<6}{r['bytes']:>6}"
        )

    body = lines(ev, line)
    if len({len(x) for x in body.splitlines()}) != 1:
        raise ValueError("fixed-width lines differ in length")
    write(
        "initech_fw_fixed.log",
        ev,
        body,
        fmt="fixed_width",
        expected_model="Network_Traffic",
        notes="fixed-width columns, identical line lengths (the last column right-aligned so "
        "no line ends in a space), padding trimmed from values",
        extra={
            "columns": [
                [0, 19],
                [20, 26],
                [26, 30],
                [30, 46],
                [46, 52],
                [52, 68],
                [68, 74],
                [74, 80],
            ],
            "trim": True,
        },
    )


# --- encodings --------------------------------------------------------------------------------


def utf16() -> None:
    ev = auth_events(123, "vpn03.example.com")
    names = ["zoë", "jürgen", "ångström", "renée"]
    out = []
    for i, (t, c, r, cim) in enumerate(ev):
        user = names[i % len(names)]
        out.append((t, c, {**r, "user": user}, {**cim, "user": user}))
    text = lines(out, lambda t, r: f"time={_iso(t)} " + " ".join(f"{k}={v}" for k, v in r.items()))
    write(
        "acme_vpn_utf16.log",
        out,
        b"\xff\xfe" + text.encode("utf-16-le"),
        fmt="kv",
        encoding="utf-16-le",
        expected_model="Authentication",
        notes="key=value in UTF-16 little endian with a BOM; non-ASCII user names; raw bytes "
        "kept, CHARSET = UTF-16LE",
        extra={"bom": True},
    )


def latin1() -> None:
    ev = web_events(124)
    out = []
    for t, c, r, cim in ev:
        uri = r["uri_stem"].rstrip("/") + "/café"
        out.append((t, c, {**r, "uri_stem": uri, "username": "renée"}, {**cim, "uri_path": uri}))
        out[-1][3]["user"] = "renée"

    def line(t: datetime, r: dict) -> str:
        return (
            f"time={_iso(t)} src={r['c_ip']} method={r['method']} uri={r['uri_stem']} "
            f"status={r['status']} bytes={r['bytes']} user={r['username']} dest={r['s_ip']}"
        )

    write(
        "globex_web_latin1.log",
        out,
        lines(out, line).encode("latin-1"),
        fmt="kv",
        encoding="iso-8859-1",
        expected_model="Web",
        notes="key=value in ISO-8859-1 (é is the single byte 0xE9, invalid as UTF-8)",
    )


# --- selection fixtures -----------------------------------------------------------------------


def no_fit() -> None:
    rng, ev = _rng(125), []
    for t in _times(rng):
        raw = {
            "sensor": f"boiler-{rng.randint(1, 4)}",
            "temp_c": f"{rng.uniform(60, 80):.1f}",
            "pressure_kpa": f"{rng.uniform(180, 240):.1f}",
            "humidity": str(rng.randint(30, 60)),
            "state": rng.choice(["nominal", "nominal", "warm"]),
        }
        ev.append((t, "telemetry", raw, {}))
    write(
        "initech_boiler.log",
        ev,
        lines(ev, lambda t, r: f"{_iso(t)} " + " ".join(f"{k}={v}" for k, v in r.items())),
        fmt="kv",
        expected_model=None,
        notes="boiler sensor telemetry: no CIM model fits; built without CIM mapping",
    )


def misleading() -> None:
    """Field names point at Authentication (user, login, account) but the values are network
    flows: user holds source IPs, port holds destination IPs. Values decide (design 7.16)."""
    ev = []
    for t, c, r, cim in traffic_events(126):
        raw = {
            "user": r["src"],
            "port": r["dst"],
            "login": r["sport"],
            "account": r["dport"],
            "result": r["action"],
            "proto": r["proto"],
            "bytes": r["bytes"],
        }
        ev.append((t, c, raw, cim))
    write(
        "globex_misleading.log",
        ev,
        lines(ev, lambda t, r: f"ts={_iso(t)} " + " ".join(f"{k}={v}" for k, v in r.items())),
        fmt="kv",
        expected_model="Network_Traffic",
        notes="misleading names: user and port hold IP addresses, login and account hold ports",
        extra={"misleading": {"user": "src", "port": "dest", "login": "src_port"}},
    )


def main() -> None:
    for make in (
        syslog_json,
        syslog_kv,
        syslog_cef,
        cef,
        cef_injection,
        cef_escaped,
        leef1,
        leef2,
        leef_escaped,
        xml,
        xml_injection,
        xxe,
        billion_laughs,
        multiline_text,
        multiline_json,
        w3c,
        w3c_rotated,
        csv_header,
        csv_header_repeated,
        tsv,
        pipe,
        fixed_width,
        utf16,
        latin1,
        no_fit,
        misleading,
    ):
        make()


if __name__ == "__main__":
    main()
