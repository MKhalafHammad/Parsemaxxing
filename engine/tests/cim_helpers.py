"""Synthetic Splunk_SA_CIM-shaped packages and spec bundles, built in memory for tests.

Never a real package or a real .spec file: the model, dataset and field names follow the CIM
(the bundled cim_spec.json fixture for Authentication, Network_Traffic and Web), every
description and every spec line is written here. `cim_package` gives a 6.3.0-shaped or an
8.x-shaped package (same definitions, different JSON layout, so both normalize the same except
where the 8.x set deliberately differs); `hostile_package` gives one refused variant per kind;
`spec_text` / `spec_bundle` give a props.conf.spec-like file and a Splunk spec bundle.
"""

import copy
import io
import json
import tarfile

CIM_6 = "6.3.0"
CIM_8 = "8.7.0"  # the newest 8.x the lab pins (cim_spec.json)
APP = "Splunk_SA_CIM"


def f(rec: bool = False, values: list[str] | None = None, type_: str = "string") -> dict:
    return {"type": type_, "recommended": rec, "expected_values": values or []}


R = f(True)
NUM = f(True, type_="number")
ACTION_AUTH = ["success", "failure", "pending", "error"]
HTTP_METHODS = ["GET", "PUT", "POST", "DELETE", "HEAD", "OPTIONS", "CONNECT", "TRACE"]
HTTP_STATUS = [
    *(str(c) for c in (100, 101, 200, 201, 202, 204, 206, 301, 302, 303, 304, 307, 308)),
    *(str(c) for c in (400, 401, 403, 404, 405, 408, 409, 410, 429, 500, 501, 502, 503, 504)),
]

# model -> dataset -> (parent or None, own constraint, fields, calculated fields)
MODELS: dict[str, dict[str, tuple]] = {
    "Authentication": {
        "Authentication": (
            None,
            "(`cim_Authentication_indexes`) tag=authentication NOT (action=success user=*$)",
            {
                "action": f(True, ACTION_AUTH),
                "app": R,
                "dest": R,
                "src": R,
                "src_user": R,
                "user": R,
                "src_nt_host": f(),
                "authentication_method": f(),
                "duration": f(type_="number"),
            },
            {},
        ),
        "Default_Authentication": ("Authentication", 'tag="default"', {}, {}),
        "Privileged_Authentication": ("Authentication", 'tag="privileged"', {}, {}),
        "Failed_Authentication": ("Authentication", 'action="failure" OR result="failure"', {}, {}),
        "Successful_Authentication": (
            "Authentication",
            'action="success" OR result="success"',
            {},
            {},
        ),
        "Failed_Default_Authentication": ("Default_Authentication", 'action="failure"', {}, {}),
    },
    "Network_Traffic": {
        "All_Traffic": (
            None,
            "(`cim_Network_Traffic_indexes`) tag=network tag=communicate",
            {
                "action": f(True, ["allowed", "blocked", "teardown"]),
                "bytes": NUM,
                "bytes_in": NUM,
                "bytes_out": NUM,
                "dest": R,
                "dest_port": NUM,
                "dvc": R,
                "rule": R,
                "src": R,
                "src_port": NUM,
                "transport": f(True, ["tcp", "udp", "icmp"]),
                "user": R,
                "vendor_product": R,
                "direction": f(False, ["inbound", "outbound"]),
                "tcp_flag": f(False, ["SYN", "ACK", "FIN", "RST", "URG", "PSH"]),
            },
            {"is_Allowed_Traffic": f(type_="boolean")},
        ),
        "Traffic_By_Action": ("All_Traffic", "action=*", {}, {}),
        "Allowed_Traffic": ("Traffic_By_Action", "action=allowed", {}, {}),
        "Blocked_Traffic": ("Traffic_By_Action", "action=blocked", {}, {}),
    },
    "Web": {
        "Web": (
            None,
            "(`cim_Web_indexes`) tag=web",
            {
                "action": R,
                "bytes": NUM,
                "bytes_in": NUM,
                "bytes_out": NUM,
                "dest": R,
                "http_content_type": R,
                "http_method": f(True, HTTP_METHODS),
                "http_referrer": R,
                "http_user_agent": R,
                "src": R,
                "status": f(True, HTTP_STATUS),
                "url": R,
                "user": R,
                "vendor_product": R,
                "uri_path": f(),
                "cached": f(False, ["true", "false", "1", "0"]),
            },
            {"url_domain": R, "http_referrer_domain": R},  # calculated in the package
        ),
        "Proxy": ("Web", "tag=proxy", {}, {}),
        "Storage": ("Web", "tag=storage", {}, {}),
    },
    "Intrusion_Detection": {
        "IDS_Attacks": (
            None,
            "(`cim_Intrusion_Detection_indexes`) tag=ids tag=attack",
            {
                "action": f(True, ["allowed", "blocked"]),
                "category": R,
                "dest": R,
                "dvc": R,
                "ids_type": f(True, ["network", "host", "application", "wireless"]),
                "severity": f(True, ["critical", "high", "medium", "low", "informational"]),
                "signature": R,
                "signature_id": R,
                "src": R,
                "user": R,
                "vendor_product": R,
                "dest_port": f(type_="number"),
                "src_port": f(type_="number"),
                "transport": f(),
            },
            {},
        ),
        "Network_IDS_Attacks": ("IDS_Attacks", 'ids_type="network"', {}, {}),
        "Host_IDS_Attacks": ("IDS_Attacks", 'ids_type="host"', {}, {}),
    },
    "Malware": {
        "Malware_Attacks": (
            None,
            "(`cim_Malware_indexes`) tag=malware tag=attack",
            {
                "action": f(True, ["allowed", "blocked", "deferred"]),
                "category": R,
                "dest": R,
                "file_hash": R,
                "file_name": R,
                "file_path": R,
                "signature": R,
                "src": R,
                "user": R,
                "vendor_product": R,
            },
            {},
        ),
        "Allowed_Malware": ("Malware_Attacks", 'action="allowed"', {}, {}),
        "Blocked_Malware": ("Malware_Attacks", 'action="blocked"', {}, {}),
        "Malware_Operations": (
            None,
            "(`cim_Malware_indexes`) tag=malware tag=operations",
            {"dest": R, "product_version": R, "signature_version": R, "vendor_product": R},
            {},
        ),
    },
    "Change": {
        "All_Changes": (
            None,
            "(`cim_Change_indexes`) tag=change",
            {
                "action": f(
                    True, ["acl_modified", "cleared", "created", "deleted", "modified", "read"]
                ),
                "change_type": R,
                "command": R,
                "dest": R,
                "dvc": R,
                "object": R,
                "object_attrs": R,
                "object_category": R,
                "object_id": R,
                "object_path": R,
                "result": R,
                "src": R,
                "status": f(True, ["success", "failure"]),
                "user": R,
                "vendor_product": R,
            },
            {},
        ),
        "Account_Management": ("All_Changes", "tag=account", {}, {}),
        "Auditing_Changes": ("All_Changes", "tag=audit", {}, {}),
        "Endpoint_Changes": ("All_Changes", "tag=endpoint", {}, {}),
    },
    "Network_Resolution": {
        "DNS": (
            None,
            "(`cim_Network_Resolution_indexes`) tag=network tag=resolution tag=dns",
            {
                "answer": R,
                "dest": R,
                "message_type": f(True, ["Query", "Response"]),
                "query": R,
                "query_type": f(True, ["Query", "IQuery", "Status", "Notify", "Update"]),
                "record_type": f(True, ["A", "AAAA", "CNAME", "MX", "NS", "PTR", "SOA", "TXT"]),
                "reply_code": f(True, ["NoError", "FormErr", "ServFail", "NXDomain", "Refused"]),
                "reply_code_id": R,
                "src": R,
                "vendor_product": R,
                "transport": f(),
            },
            {},
        ),
        "DNS_Query": ("DNS", 'message_type="Query"', {}, {}),
        "DNS_Response": ("DNS", 'message_type="Response"', {}, {}),
    },
    "Endpoint": {  # several roots, as in the CIM
        "Processes": (
            None,
            "(`cim_Endpoint_indexes`) tag=process tag=report",
            {
                "action": R,
                "dest": R,
                "parent_process": R,
                "process": R,
                "process_id": R,
                "process_name": R,
                "user": R,
                "vendor_product": R,
            },
            {},
        ),
        "Ports": (
            None,
            "(`cim_Endpoint_indexes`) tag=listening tag=port",
            {"dest": R, "dest_port": NUM, "state": R, "transport": R, "vendor_product": R},
            {},
        ),
        "Services": (
            None,
            "(`cim_Endpoint_indexes`) tag=service tag=report",
            {"dest": R, "service": R, "start_mode": R, "status": R, "vendor_product": R},
            {},
        ),
    },
}

# What the newest 8.x set adds over 6.3.0 (compare and the per-version diff must name these).
MODELS_8_EXTRA = {
    "Data_Access": {
        "Data_Access": (
            None,
            "(`cim_Data_Access_indexes`) tag=data tag=access",
            {"action": R, "object": R, "src": R, "user": R, "vendor_product": R},
            {},
        ),
    },
}
NT_8_FIELD = ("All_Traffic", "dest_zone")  # a field 8.x adds to Network_Traffic

FIELD_TEXT = "Synthetic test definition of {f} in {ds}."


def _field_json(name: str, owner: str, spec: dict, shape: str, i: int) -> dict:
    comment = {"description": FIELD_TEXT.format(f=name, ds=owner)}
    if spec["expected_values"] or shape == "8x":
        comment["expected_values"] = list(spec["expected_values"])
    if spec["recommended"] or shape == "8x":
        comment["recommended"] = spec["recommended"]
    out = {
        "fieldName": name,
        "owner": owner,
        "type": spec["type"],
        "fieldSearch": "",
        "required": False,
        "multivalue": False,
        "hidden": False,
        "editable": True,
        "displayName": name,
        # 6.x shapes write some comments as JSON text; the normalizer reads both
        "comment": json.dumps(comment) if shape == "6x" and i % 2 else comment,
    }
    return out if shape == "8x" else dict(reversed(out.items()))


def model_json(name: str, shape: str = "8x", definitions: dict | None = None) -> dict:
    """One data model in the package JSON shape (shape '8x' or '6x')."""
    datasets = (definitions or {**MODELS, **MODELS_8_EXTRA})[name]
    objects = []
    for ds, (parent, constraint, fields, calcs) in datasets.items():
        obj = {
            "objectName": ds,
            "displayName": ds.replace("_", " "),
            "parentName": parent or "BaseEvent",
            "comment": "",
            "fields": [
                _field_json(fn, ds, spec, shape, i) for i, (fn, spec) in enumerate(fields.items())
            ],
            "calculations": [
                {
                    "calculationType": "Eval",
                    "calculationID": f"{ds}_{cf}",
                    "expression": f'if(isnull({cf}),"unknown",{cf})',
                    "outputFields": [_field_json(cf, ds, spec, shape, 0)],
                }
                for cf, spec in calcs.items()
            ],
            "constraints": [{"search": constraint, "owner": ds}],
            "lineage": ds if parent is None else f"{parent}.{ds}",
        }
        objects.append(obj if shape == "8x" else dict(reversed(obj.items())))
    out = {
        "modelName": name,
        "displayName": name.replace("_", " "),
        "description": f"Synthetic {name} data model for tests.",
        "editable": False,
        "objectNameList": list(datasets),
        "objects": objects,
    }
    return out if shape == "8x" else dict(reversed(out.items()))


def definitions(version: str) -> dict:
    """The model definitions of a version: 6.x is MODELS, 8.x adds MODELS_8_EXTRA and a field."""
    defs = copy.deepcopy(MODELS)
    if version.startswith("8"):
        defs.update(copy.deepcopy(MODELS_8_EXTRA))
        ds, fn = NT_8_FIELD
        defs["Network_Traffic"][ds][2][fn] = f()
    return defs


def app_conf(version: str | None) -> bytes:
    lines = ["[install]", "is_configured = 0", "", "[ui]", "is_visible = false", ""]
    if version is not None:
        lines += ["[launcher]", f"version = {version}", "author = Example Test", ""]
        lines += ["[id]", f"name = {APP}", f"version = {version}", ""]
    return "\n".join(lines).encode()


def _info(name: str, data: bytes = b"", kind: bytes = tarfile.REGTYPE) -> tarfile.TarInfo:
    ti = tarfile.TarInfo(name)
    ti.type, ti.size, ti.mode, ti.mtime = kind, len(data), 0o644, 1_792_483_200
    return ti


def tgz(members: list[tuple[tarfile.TarInfo, bytes]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for ti, data in members:
            tar.addfile(ti, io.BytesIO(data) if ti.isfile() else None)
    return buf.getvalue()


def package_members(
    version: str = CIM_8,
    *,
    shape: str | None = None,
    models: dict | None = None,
    app_version: str | None = "same",
    extras: bool = True,
    app: str = APP,
) -> list[tuple[tarfile.TarInfo, bytes]]:
    """The members of a package; tests add or swap members for hostile variants."""
    shape = shape or ("6x" if version.startswith("6") else "8x")
    defs = models if models is not None else definitions(version)
    out = []
    conf_version = version if app_version == "same" else app_version
    out.append((_info(f"{app}/default/app.conf", app_conf(conf_version)), app_conf(conf_version)))
    for name in defs:
        raw = model_json(name, shape, defs)
        body = json.dumps(raw, indent=2 if shape == "8x" else None).encode()
        out.append((_info(f"{app}/default/data/models/{name}.json", body), body))
    if extras:  # what a real package also holds: never read, never run
        for path, body in (
            (f"{app}/bin/setup_hook.py", b"raise SystemExit('never run')\n"),
            (f"{app}/default/macros.conf", b"[cim_Authentication_indexes]\ndefinition = ()\n"),
            (f"{app}/lookups/example_lookup.csv", b"key,value\na,b\n"),
            (f"{app}/default/data/ui/nav/default.xml", b"<nav/>\n"),
            (f"{app}/README.txt", b"Synthetic test package.\n"),
        ):
            out.append((_info(path, body), body))
    return out


def cim_package(version: str = CIM_8, **kw) -> bytes:
    """A Splunk_SA_CIM-shaped .tgz: every model of `version` (see definitions)."""
    return tgz(package_members(version, **kw))


# --- hostile variants ---------------------------------------------------------------------------

MiB = 1024 * 1024


def _with(extra: list[tuple[tarfile.TarInfo, bytes]], version: str = CIM_8) -> bytes:
    return tgz(package_members(version) + extra)


def _link(name: str, target: str, kind: bytes) -> tuple[tarfile.TarInfo, bytes]:
    ti = _info(name, kind=kind)
    ti.linkname = target
    return ti, b""


def _deep_model(depth: int) -> bytes:
    raw = model_json("Web")
    nest: dict = {}
    cur = nest
    for _ in range(depth):
        cur["x"] = {}
        cur = cur["x"]
    raw["objects"][0]["comment"] = nest
    return json.dumps(raw).encode()


def hostile_package(kind: str) -> bytes:
    """One hostile Splunk_SA_CIM-shaped package per kind (see HOSTILE)."""
    models_dir = f"{APP}/default/data/models"
    body = json.dumps(model_json("Web")).encode()
    if kind == "traversal":
        return _with([(_info(f"{models_dir}/../../../../etc/cron.d/pmx.json", body), body)])
    if kind == "traversal_top":
        return _with([(_info("../Splunk_SA_CIM/default/data/models/Evil.json", body), body)])
    if kind == "absolute":
        return _with([(_info("/etc/cron.d/pmx", b"* * * * * root id\n"), b"* * * * * root id\n")])
    if kind == "symlink":
        return _with([_link(f"{models_dir}/Linked.json", "/etc/passwd", tarfile.SYMTYPE)])
    if kind == "hardlink":
        return _with([_link(f"{models_dir}/Hard.json", "/etc/passwd", tarfile.LNKTYPE)])
    if kind == "device":
        return _with([(_info(f"{APP}/default/null", kind=tarfile.CHRTYPE), b"")])
    if kind == "fifo":
        return _with([(_info(f"{APP}/default/pipe", kind=tarfile.FIFOTYPE), b"")])
    if kind == "oversized":
        big = b" " * (8 * MiB + 1)
        return _with([(_info(f"{APP}/lookups/huge.csv", big), big)])
    if kind == "oversized_model":
        big = body + b" " * (8 * MiB + 1 - len(body))
        return _with([(_info(f"{models_dir}/Huge.json", big), big)])
    if kind == "total":  # nine members of 7.5 MiB: each under the member cap, 67.5 MiB in total
        chunk = b"\0" * (15 * MiB // 2)
        return _with([(_info(f"{APP}/lookups/part{i}.csv", chunk), chunk) for i in range(9)])
    if kind == "too_many_members":
        return _with([(_info(f"{APP}/appserver/static/f{i}.txt", b"x"), b"x") for i in range(2001)])
    if kind == "too_many_models":
        defs = {f"Model_{i:03d}": {"Root": (None, "tag=x", {"a": R}, {})} for i in range(201)}
        return tgz(package_members(CIM_8, models=defs, extras=False))
    if kind == "deep_json":
        deep = _deep_model(80)
        return _with([(_info(f"{models_dir}/Deep.json", deep), deep)])
    if kind == "version_6_2":
        return cim_package(CIM_8, app_version="6.2.0")
    if kind == "version_9":
        return cim_package(CIM_8, app_version="9.0.0")
    if kind == "version_garbage":
        return cim_package(CIM_8, app_version="latest; rm -rf /")
    if kind == "no_app_conf":
        return tgz([m for m in package_members(CIM_8) if not m[0].name.endswith("app.conf")])
    if kind == "app_conf_without_version":
        return cim_package(CIM_8, app_version=None)
    if kind == "wrong_app":  # installing it would replace another app on the sandbox
        return cim_package(CIM_8, app="search")
    if kind == "test_app_name":
        return cim_package(CIM_8, app="TA-parsemaxxing-acme-vpn")
    if kind == "not_a_tar":
        return b"\x1f\x8b\x08\x00" + b"not really gzip" * 10
    if kind == "empty":
        return b""
    raise ValueError(kind)


HOSTILE = [
    "traversal",
    "traversal_top",
    "absolute",
    "symlink",
    "hardlink",
    "device",
    "fifo",
    "oversized",
    "oversized_model",
    "total",
    "too_many_members",
    "too_many_models",
    "deep_json",
    "version_6_2",
    "version_9",
    "version_garbage",
    "no_app_conf",
    "app_conf_without_version",
    "wrong_app",
    "test_app_name",
    "not_a_tar",
    "empty",
]


# --- spec files and bundles ---------------------------------------------------------------------

# Written for the tests in the spec-file layout (stanza, `key = <type>`, `* ` lines, Default:,
# DEPRECATED). Not Splunk's text: a repo test greps for the real spec headers.
PROPS_SPEC = """\
# Synthetic props spec for Parsemaxxing tests.

[<spec>]
* A sourcetype, source:: or host:: stanza.

SHOULD_LINEMERGE = <boolean>
* Whether lines are merged into events.
* Default: true

LINE_BREAKER = <regular expression>
* Where the stream is broken into lines.

BREAK_ONLY_BEFORE = <regular expression>
* Used only with line merging.

MUST_BREAK_AFTER = <regular expression>
* Used only with line merging.

MUST_NOT_BREAK_AFTER = <regular expression>
* DEPRECATED. Kept for old add-ons only.

TIME_PREFIX = <regular expression>
TIME_FORMAT = <strptime-style format>
MAX_TIMESTAMP_LOOKAHEAD = <integer>
* Default: 128

TZ = <timezone identifier>
TRUNCATE = <non-negative integer>
* Default: 10000

MAX_EVENTS = <integer>
CHARSET = <string>
* Default: ASCII

KV_MODE = [none|auto|auto_escaped|multi|json|xml]
* Default: auto

EXTRACT-<class> = <regular expression>
REPORT-<class> = <transform stanza name>, ...
FIELDALIAS-<class> = <source field> AS <destination field>
EVAL-<fieldname> = <eval statement>
TRANSFORMS-<class> = <transform stanza name>, ...
SEDCMD-<class> = <sed script>
"""

TRANSFORMS_SPEC = """\
# Synthetic transforms spec for Parsemaxxing tests.

[<unique_transform_stanza_name>]
REGEX = <regular expression>
FORMAT = <string>
DELIMS = <quoted string list>
FIELDS = <quoted string list>
DEST_KEY = <KEY>
"""

EVENTTYPES_SPEC = """\
# Synthetic eventtypes spec for Parsemaxxing tests.

[<$EVENTTYPE>]
search = <string>
"""

TAGS_SPEC = """\
# Synthetic tags spec for Parsemaxxing tests.

[<fieldname>=<value>]
<tag1> = <enabled|disabled>
"""

SPECS = {
    "props": PROPS_SPEC,
    "transforms": TRANSFORMS_SPEC,
    "eventtypes": EVENTTYPES_SPEC,
    "tags": TAGS_SPEC,
}


def spec_text(file: str = "props", drop: tuple[str, ...] = ()) -> str:
    """A spec file's text, without the lines of the keys in `drop` (a key the version lacks)."""
    text = SPECS[file]
    return "".join(
        line
        for line in text.splitlines(keepends=True)
        if not any(line.startswith(f"{k} =") for k in drop)
    )


def spec_bundle(
    version: str = "10.2.0", root: str = "", drop: tuple[str, ...] = (), extra: list | None = None
) -> bytes:
    """A spec bundle .tgz: splunk.version and system/README/*.conf.spec (root e.g. 'etc/')."""
    members = []
    ver = f"VERSION={version}\nBUILD=0123456789ab\nPRODUCT=splunk\nPLATFORM=Linux-x86_64\n"
    members.append((_info(f"{root}splunk.version", ver.encode()), ver.encode()))
    for name in SPECS:
        body = spec_text(name, drop).encode()
        members.append((_info(f"{root}system/README/{name}.conf.spec", body), body))
    junk = b"#!/bin/sh\necho never run\n"
    members.append((_info(f"{root}system/bin/hook.sh", junk), junk))
    return tgz(members + (extra or []))
