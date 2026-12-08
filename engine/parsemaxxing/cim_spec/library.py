"""The CIM library: read an uploaded Splunk_SA_CIM package and normalize its models (design 7.16).

Only `<app>/default/app.conf` (for the version) and `<app>/default/data/models/*.json` are read,
in memory, under the safe-tar rules; nothing in the package is extracted or run. Each model is
normalized to datasets (root and children), fields (type, recommended, description, expected
values) and the tags each dataset's constraint needs. The same normalizer reads the REST shape
(`datamodel/model`), so a package and an environment compare by one canonical hash.
"""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field

from parsemaxxing.environments.versions import cim_unaccepted
from parsemaxxing.formats.safe import UnsafeInput, parse_json
from parsemaxxing.tools.safe_tar import ArchiveRefused, read_members

CIM_APP = "Splunk_SA_CIM"
MAX_MODELS = 200
MAX_MODEL_DEPTH = 64
MAX_FIELDS = 2000
MAX_VALUES = 500
MAX_TEXT = 2000
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,99}")
FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]{0,99}")
APP_CONF = re.compile(r"[^/]+/default/app\.conf")
MODEL_JSON = re.compile(r"[^/]+/default/data/models/[^/]+\.json")
# tag=x or tag="x" outside a NOT (...) group; tag names follow the gate's tag pattern.
TAG = re.compile(r'\btag\s*=\s*"?([A-Za-z0-9_:-]+)"?')
NOT_GROUP = re.compile(r"\bNOT\s*\([^()]*\)|\bNOT\s+\S+")


class CimPackageRefused(ValueError):
    """The upload is not an acceptable Splunk_SA_CIM package; the message says why."""


@dataclass
class Field:
    type: str = "string"
    recommended: bool = False
    description: str = ""
    expected_values: list[str] = field(default_factory=list)


@dataclass
class Dataset:
    name: str
    parent: str | None
    constraint: str  # this dataset's own constraint (the parent's chain removed)
    tags: list[str]  # tag= terms of its own and every ancestor's constraint
    fields: dict[str, Field]  # its own and inherited fields


@dataclass
class Model:
    name: str
    datasets: dict[str, Dataset]
    sha256: str = ""


@dataclass
class CimPackage:
    version: str
    sha256: str
    models: dict[str, Model]


def _text(value, cap: int = MAX_TEXT) -> str:
    return value[:cap] if isinstance(value, str) else ""


def _values(value) -> list[str]:
    if isinstance(value, str):  # some versions write a comma list
        value = [v.strip() for v in value.split(",")]
    if not isinstance(value, list):
        return []
    return [v[:200] for v in value if isinstance(v, str) and v][:MAX_VALUES]


def _comment(raw) -> dict:
    """A field's comment: a dict (8.x and most 6.x fields), JSON text, or plain description."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.lstrip().startswith("{"):
        try:
            parsed = parse_json(raw, max_depth=8, max_bytes=64 * 1024)
        except UnsafeInput:
            return {"description": raw}
        return parsed if isinstance(parsed, dict) else {}
    return {"description": raw} if isinstance(raw, str) else {}


def _field(raw: dict) -> tuple[str, Field] | None:
    name = raw.get("fieldName")
    if not isinstance(name, str):
        return None
    if not FIELD_NAME.fullmatch(name):
        raise CimPackageRefused(f"field name {name[:100]!r} is not allowed")
    c = _comment(raw.get("comment"))
    rec = c.get("recommended", False)
    return name, Field(
        type=_text(raw.get("type"), 40) or "string",
        recommended=rec is True or (isinstance(rec, str) and rec.lower() == "true"),
        description=_text(c.get("description") or raw.get("description") or ""),
        expected_values=_values(c.get("expected_values")),
    )


def tags_of(constraint: str) -> list[str]:
    return list(dict.fromkeys(TAG.findall(NOT_GROUP.sub(" ", constraint))))


def _build(name: str, objects: list[tuple[str, str | None, list[str], dict[str, Field]]]) -> Model:
    """Datasets with inherited fields, own constraints and inherited tags, then the hash."""
    by_name = {o[0]: o for o in objects}
    done: dict[str, Dataset] = {}
    chains: dict[str, list[str]] = {}

    def build(ds: str, seen: tuple[str, ...] = ()) -> Dataset:
        if ds in done:
            return done[ds]
        if ds in seen or len(seen) > MAX_MODEL_DEPTH:
            raise CimPackageRefused(f"model {name}: dataset parents form a loop at {ds}")
        _, parent, constraints, own_fields = by_name[ds]
        parent = parent if parent in by_name and parent != ds else None
        up = build(parent, (*seen, ds)) if parent else None
        parent_chain = chains[parent] if parent else []
        own = [c for c in constraints if c not in parent_chain]
        chains[ds] = parent_chain + own
        constraint = " ".join(own)
        fields = dict(up.fields) if up else {}
        fields.update(own_fields)
        tags = list(dict.fromkeys([*(up.tags if up else []), *tags_of(constraint)]))
        done[ds] = Dataset(ds, parent, constraint, tags, dict(sorted(fields.items())))
        return done[ds]

    for ds in by_name:
        build(ds)
    model = Model(name, {k: done[k] for k in sorted(done)})
    model.sha256 = hashlib.sha256(_canonical(model)).hexdigest()
    return model


def _canonical(model: Model) -> bytes:
    body = asdict(model)
    body.pop("sha256")
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def normalize_model(raw: dict) -> Model:
    """A data model definition (package JSON, or the REST `description` JSON) normalized."""
    if not isinstance(raw, dict) or not isinstance(raw.get("objects"), list):
        raise CimPackageRefused("not a data model definition (no objects list)")
    name = raw.get("modelName")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise CimPackageRefused(f"model name {str(name)[:100]!r} is not allowed")
    objects = []
    for obj in raw["objects"]:
        if not isinstance(obj, dict):
            continue
        ds = obj.get("objectName")
        if not isinstance(ds, str) or not NAME.fullmatch(ds):
            raise CimPackageRefused(f"model {name}: dataset name {str(ds)[:100]!r} not allowed")
        parent = obj.get("parentName") if isinstance(obj.get("parentName"), str) else None
        constraints = [
            _text(c.get("search"))
            for c in obj.get("constraints") or []
            if isinstance(c, dict) and c.get("search")
        ]
        raw_fields = [f for f in obj.get("fields") or [] if isinstance(f, dict)]
        for calc in obj.get("calculations") or []:
            if isinstance(calc, dict):
                raw_fields += [f for f in calc.get("outputFields") or [] if isinstance(f, dict)]
        if len(raw_fields) > MAX_FIELDS:
            raise CimPackageRefused(f"model {name}: more than {MAX_FIELDS} fields in {ds}")
        fields = dict(f for f in map(_field, raw_fields) if f)
        objects.append((ds, parent, constraints, fields))
    if not objects:
        raise CimPackageRefused(f"model {name} has no datasets")
    return _build(name, objects)


def model_to_dict(model: Model) -> dict:
    return asdict(model)


def model_from_dict(data: dict) -> Model:
    """A stored normalized model (cim_models.definition) back as a Model, hash re-checked."""
    datasets = {
        k: Dataset(
            d["name"],
            d["parent"],
            d["constraint"],
            list(d["tags"]),
            {f: Field(**v) for f, v in d["fields"].items()},
        )
        for k, d in data["datasets"].items()
    }
    model = Model(data["name"], datasets)
    model.sha256 = hashlib.sha256(_canonical(model)).hexdigest()
    if data.get("sha256") and data["sha256"] != model.sha256:
        raise CimPackageRefused(f"stored model {model.name} does not match its hash")
    return model


def _app_version(text: str) -> str | None:
    """version from [id], else [launcher], of an app.conf."""
    stanza, found = "", {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            stanza = line[1:-1].strip()
        elif stanza in ("id", "launcher"):
            key, sep, value = line.partition("=")
            if sep and key.strip() == "version":
                found[stanza] = value.strip()
    return found.get("id") or found.get("launcher")


def read_package(data: bytes) -> CimPackage:
    """Read and normalize a Splunk_SA_CIM package; CimPackageRefused names any problem."""
    try:
        # Every member inside Splunk_SA_CIM/: the same bytes are installed on sandboxes, and
        # splunkd would unpack any other top folder as another app.
        members = read_members(
            data, lambda n: bool(APP_CONF.fullmatch(n) or MODEL_JSON.fullmatch(n)), root=CIM_APP
        )
    except ArchiveRefused as e:
        raise CimPackageRefused(str(e)) from None
    confs = [n for n in members if APP_CONF.fullmatch(n)]
    if len(confs) != 1:
        raise CimPackageRefused("the package must contain exactly one default/app.conf")
    app = confs[0].split("/", 1)[0]
    try:
        version = _app_version(members[confs[0]].decode("utf-8"))
    except UnicodeDecodeError:
        raise CimPackageRefused("default/app.conf is not UTF-8") from None
    if not version:
        raise CimPackageRefused("default/app.conf has no version")
    problem = cim_unaccepted(version)
    if problem:
        raise CimPackageRefused(problem)
    files = sorted(n for n in members if MODEL_JSON.fullmatch(n))
    if len(files) > MAX_MODELS:
        raise CimPackageRefused(f"more than {MAX_MODELS} data models")
    models: dict[str, Model] = {}
    for name in files:
        if name.split("/", 1)[0] != app:
            raise CimPackageRefused(f"{name[:200]!r} is outside the app {app}")
        try:
            raw = parse_json(members[name].decode("utf-8"), max_depth=MAX_MODEL_DEPTH)
        except (UnicodeDecodeError, UnsafeInput) as e:
            raise CimPackageRefused(f"{name[:200]!r}: {e}") from None
        model = normalize_model(raw)
        if model.name in models:
            raise CimPackageRefused(f"model {model.name} is defined twice")
        models[model.name] = model
    if not models:
        raise CimPackageRefused("the package has no data models")
    return CimPackage(version, hashlib.sha256(data).hexdigest(), models)


def compare(a: Model, b: Model) -> list[str]:
    """What changed from a to b: datasets, fields, flags, values and constraints."""
    out = []
    for ds in sorted(set(a.datasets) | set(b.datasets)):
        x, y = a.datasets.get(ds), b.datasets.get(ds)
        if x is None:
            out.append(f"dataset {ds} added")
            continue
        if y is None:
            out.append(f"dataset {ds} removed")
            continue
        if x.parent != y.parent:
            out.append(f"{ds}: parent changed from {x.parent} to {y.parent}")
        if x.constraint != y.constraint:
            out.append(f"{ds}: constraint changed from {x.constraint!r} to {y.constraint!r}")
        for f in sorted(set(x.fields) | set(y.fields)):
            fx, fy = x.fields.get(f), y.fields.get(f)
            if fx is None:
                out.append(f"{ds}.{f}: field added")
            elif fy is None:
                out.append(f"{ds}.{f}: field removed")
            else:
                if fx.type != fy.type:
                    out.append(f"{ds}.{f}: type changed from {fx.type} to {fy.type}")
                if fx.recommended != fy.recommended:
                    out.append(f"{ds}.{f}: recommended changed to {fy.recommended}")
                added = [v for v in fy.expected_values if v not in fx.expected_values]
                removed = [v for v in fx.expected_values if v not in fy.expected_values]
                if added:
                    out.append(f"{ds}.{f}: expected values added {added}")
                if removed:
                    out.append(f"{ds}.{f}: expected values removed {removed}")
                if fx.description != fy.description:
                    out.append(f"{ds}.{f}: description changed")
    return out
