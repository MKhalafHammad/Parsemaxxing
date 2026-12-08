"""Synthetic Splunk_SA_CIM-shaped packages built at test time (never a real package)."""

import io
import json
import tarfile

APP = "Splunk_SA_CIM"


def model_json(name: str = "Acme_Auth", shape: str = "8x") -> dict:
    """A small synthetic model. 8x: comment is a dict; 6x: comment is JSON text with a comma
    list of expected values and a string flag (the older spelling the normalizer accepts)."""

    def fld(n, rec=False, values=(), typ="string"):
        if shape == "8x":
            comment = {"description": f"the {n}", "recommended": rec}
            if values:
                comment["expected_values"] = list(values)
        else:
            comment = {"description": f"the {n}", "recommended": "true" if rec else "false"}
            if values:
                comment["expected_values"] = ",".join(values)
            comment = json.dumps(comment)
        return {"fieldName": n, "type": typ, "comment": comment}

    return {
        "modelName": name,
        "displayName": name,
        "objects": [
            {
                "objectName": name,
                "parentName": "BaseEvent",
                "constraints": [{"search": f"(`cim_{name}_indexes`) tag=acmeauth NOT (tag=x)"}],
                "fields": [
                    fld("action", True, ("success", "failure")),
                    fld("src", True, typ="ipv4"),
                    fld("user", True),
                    fld("note"),
                ],
                "calculations": [{"outputFields": [fld("dest_port", True, typ="number")]}],
            },
            {
                "objectName": "Failed_" + name,
                "parentName": name,
                "constraints": [{"search": 'action="failure"'}],
                "fields": [],
            },
            {
                "objectName": "Special_" + name,
                "parentName": name,
                "constraints": [{"search": 'tag="special"'}],
                "fields": [fld("extra")],
            },
        ],
    }


def add(tar: tarfile.TarFile, name: str, data: bytes = b"", **attrs) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    for k, v in attrs.items():
        setattr(info, k, v)
    tar.addfile(info, io.BytesIO(data) if data or info.isfile() else None)


def cim_tgz(
    version: str | None = "8.5.0",
    models: list[dict] | None = None,
    extra=None,
    app_conf: bytes | None = None,
) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        add(tar, f"{APP}/", type=tarfile.DIRTYPE)
        conf = app_conf
        if conf is None:
            conf = (
                f"[launcher]\nversion = {version}\n".encode()
                if version
                else b"[launcher]\nauthor = acme\n"
            )
        add(tar, f"{APP}/default/app.conf", conf)
        for m in models if models is not None else [model_json()]:
            add(tar, f"{APP}/default/data/models/{m['modelName']}.json", json.dumps(m).encode())
        add(tar, f"{APP}/bin/ignored.py", b"raise SystemExit('never run')\n")
        for fn in extra or []:
            fn(tar)
    return buf.getvalue()
