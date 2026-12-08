"""The CIM library, each environment's CIM state and spec bundles over HTTP (design 7.16, 7.12;
Phase 17c). Mounted by api/app.py; storage in orchestrator/cim_library.py and specs.py.

- Reads are Viewer. Upload, refresh, the installed-version and definitions choice, install on
  the sandbox, spec upload and collect need an admin session and are audited in `auth_events`,
  refused ones too.
- Uploads are write-once: no route deletes or replaces a CIM package or a spec bundle. Their
  refusals carry a stable `reason` code and the member name (UX C2) inside the error envelope.
- An environment's page shows only its own values; library pages show other environments'
  names (shared resources) and only a count of modified ones.
- Nothing from an uploaded package is ever run: packages are read in memory (safe tar).
"""

import hashlib
import logging
import re
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from parsemaxxing import config
from parsemaxxing.api.settings_api import _audit, _vault
from parsemaxxing.auth.policy import AdminSession, StoreDep, Viewer
from parsemaxxing.cim_spec.library import CimPackageRefused, model_from_dict, tags_of
from parsemaxxing.environments import connectivity, net
from parsemaxxing.environments import store as es
from parsemaxxing.environments.versions import cim_unaccepted
from parsemaxxing.formats.safe import UnsafeInput, parse_json
from parsemaxxing.guardrails.spec_keys import SpecRefused
from parsemaxxing.orchestrator import cim_library, specs
from parsemaxxing.ta_store import PackageStore
from parsemaxxing.ta_store.store import IntegrityError, MissingPackage
from parsemaxxing.tools.splunk_client import SplunkClient, SplunkError

log = logging.getLogger("parsemaxxing.api.cim")
router = APIRouter()
LAB = config.V1_ENVIRONMENT
CIM_VERSION_RE = r"^\d{1,3}\.\d{1,4}\.\d{1,4}$"
SHA_RE = r"^[0-9a-f]{64}$"
SPLUNK_VERSION_RE = r"^\d{1,3}(\.\d{1,4}){1,3}$"
ENV_RE = r"^[a-z0-9][a-z0-9_-]{0,62}$"
MODEL_RE = r"^[A-Za-z][A-Za-z0-9_]{0,99}$"
CimVersionPath = Annotated[str, PathParam(pattern=CIM_VERSION_RE, max_length=20)]
EnvPath = Annotated[str, PathParam(pattern=ENV_RE)]
ModelPath = Annotated[str, PathParam(pattern=MODEL_RE)]
CimVersion = Annotated[str, Field(pattern=CIM_VERSION_RE, max_length=20)]
Limit = Annotated[int, Query(ge=1, le=200)]
MAX_UPLOAD = 64 * 1024 * 1024
SEARCH_ROLES = {"standalone", "search_head", "shc_member"}
CIM_VERSION = re.compile(r"\d{1,3}\.\d{1,4}\.\d{1,4}")
DM_NAME = re.compile(MODEL_RE)

# Refusal messages of the package and bundle readers -> stable reason codes (UX C2).
REASONS = (
    ("outside the supported range", "version_not_accepted"),
    ("must be x.y.z", "version_not_accepted"),
    ("is not supported", "unsupported_splunk_version"),
    ("not a readable tar archive", "not_gzip_tar"),
    ("archive larger than", "total_too_large"),
    ("archive content over", "total_too_large"),
    ("link member", "link_or_device"),
    ("special member", "link_or_device"),
    ("unsafe member path", "unsafe_path"),
    ("is outside", "unsafe_path"),
    ("members", "too_many_members"),
    ("is over", "member_too_large"),
    ("nested deeper", "model_too_deep"),
    ("more than 200 data models", "too_many_models"),
    ("no data models", "no_models"),
    ("no version", "no_version"),
    ("app.conf", "no_version"),
    ("splunk.version", "no_splunk_version"),
    ("no readable VERSION", "no_splunk_version"),
    ("no .conf.spec", "no_spec_files"),
    ("larger than", "spec_too_large"),
    ("keys", "spec_too_large"),
)
QUOTED = re.compile(r"""'([^']{1,300})'|"([^"]{1,300})\"""")


def _reason(message: str) -> tuple[str, str | None]:
    code = next((c for needle, c in REASONS if needle in message), "refused")
    m = QUOTED.search(message)
    member = (m.group(1) or m.group(2))[:120] if m else None
    return code, member


def _refused(request: Request, message: str, status: int = 422, **extra) -> JSONResponse:
    """The error envelope with the reason code and member name (never server internals)."""
    code, member = _reason(message)
    rid = getattr(request.state, "request_id", "")
    error = {
        "code": "invalid_request" if status == 422 else "conflict",
        "message": message[:500],
        "request_id": rid,
        "reason": extra.pop("reason", code),
        "member": member,
        **extra,
    }
    return JSONResponse({"error": error, "detail": error["message"]}, status)


def _store(request: Request) -> PackageStore:
    return PackageStore(request.app.state.settings.store_root)


@contextmanager
def _write(request: Request, store, who, event: str, **detail) -> Iterator[dict]:
    """Audited (success or failure); store refusals become their HTTP errors."""
    extra = dict(detail)
    try:
        yield extra
    except es.Refused as e:
        _audit(request, store, who, event, "failure", status=e.status, **extra)
        raise HTTPException(e.status, e.message) from None
    except HTTPException as e:
        _audit(request, store, who, event, "failure", status=e.status_code, **extra)
        raise
    _audit(request, store, who, event, **extra)


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _installed(conn) -> list[dict]:
    """Every environment with its installed CIM version (last read or entered)."""
    return conn.execute(
        "SELECT e.id, e.name, e.kind, CASE WHEN c.environment IS NULL THEN e.cim_version"
        " ELSE c.installed_version END AS version FROM environments e"
        " LEFT JOIN env_cim c ON c.environment = e.id ORDER BY e.id"
    ).fetchall()


def _modified_count(conn, version: str) -> int:
    row = conn.execute(
        "SELECT count(DISTINCT c.environment) AS n FROM env_cim c"
        " JOIN env_cim_models m ON m.environment = c.environment"
        " JOIN cim_models p ON p.version = c.installed_version AND p.model = m.model"
        " WHERE c.installed_version = %s AND m.sha256 IS NOT NULL AND m.sha256 <> p.sha256",
        (version,),
    ).fetchone()
    return row["n"]


def _env_ref(r: dict) -> dict:
    return {"id": r["id"], "name": r["name"], "kind": r["kind"]}


def _read_upload(file: UploadFile) -> bytes:
    """Plain (threadpool) routes read the spooled upload synchronously."""
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "request body too large")
    return data


# --- CIM library -----------------------------------------------------------------------------


@router.get("/cim/library")
def list_library(_: Viewer, store: StoreDep, limit: Limit = 200) -> dict:
    """Uploaded versions (newest first) and Missing ones (installed somewhere, not uploaded)."""
    conn = store.conn
    envs = _installed(conn)
    rows = cim_library.packages(conn)[:limit]
    uploaded = {r["version"] for r in cim_library.packages(conn)}
    missing: dict[str, list[dict]] = {}
    for e in envs:
        if e["version"] and e["version"] not in uploaded:
            missing.setdefault(e["version"], []).append(_env_ref(e))
    return {
        "packages": [
            {
                **cim_library.package_summary(r),
                "status": "uploaded",
                "installed_in": [_env_ref(e) for e in envs if e["version"] == r["version"]],
                "modified_in": _modified_count(conn, r["version"]),
            }
            for r in rows
        ],
        "missing": [
            {"version": v, "status": "missing", "installed_in": names}
            for v, names in sorted(missing.items(), reverse=True)
        ],
    }


@router.post("/cim/library", status_code=201, response_model=None)
def upload_library(
    who: AdminSession,
    request: Request,
    store: StoreDep,
    file: Annotated[UploadFile, File()],
    expected_version: Annotated[str | None, Form(pattern=CIM_VERSION_RE, max_length=20)] = None,
    expected_sha256: Annotated[str | None, Form(pattern=SHA_RE)] = None,
) -> dict | JSONResponse:
    """A plain route: the tar, JSON and database work runs in the threadpool, never on the
    event loop. expected_sha256: the checksum Splunkbase publishes, compared before anything
    is read."""
    data = _read_upload(file)
    event = "cim_upload"
    sha = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and expected_sha256 != sha:
        _audit(
            request,
            store,
            who,
            event,
            "failure",
            reason="checksum_mismatch",
            expected_sha256=expected_sha256,
            sha256=sha,
        )
        return _refused(
            request,
            f"The file's SHA-256 ({sha[:12]}…) is not the expected one ({expected_sha256[:12]}…).",
            reason="checksum_mismatch",
            sha256=sha,
        )
    try:
        result = cim_library.upload(store.conn, _store(request), data, who.username)
    except CimPackageRefused as e:
        reason, _ = _reason(str(e))
        _audit(request, store, who, event, "failure", reason=reason, size=len(data))
        return _refused(request, str(e))
    except cim_library.VersionConflict as e:
        _audit(request, store, who, event, "failure", reason="version_conflict", version=e.version)
        return _refused(request, str(e), 409, reason="version_conflict", sha256=e.sha256)
    _audit(
        request,
        store,
        who,
        event,
        version=result["version"],
        sha256=result["sha256"],
        expected_sha256=expected_sha256,
        created=result["created"],
    )
    return {
        **result,
        "expected_version": expected_version,
        "matches_expected": None
        if expected_version is None
        else expected_version == result["version"],
        # environments that can run CIM work again (their installed version is this one)
        "unblocked": [
            _env_ref(e) for e in _installed(store.conn) if e["version"] == result["version"]
        ],
    }


def _package_or_404(conn, version: str) -> dict:
    row = cim_library.package_row(conn, version)
    if row is None:
        raise HTTPException(404, f"Splunk_SA_CIM {version} isn't in the library.")
    return row


@router.get("/cim/library/{version}")
def get_library_version(version: CimVersionPath, _: Viewer, store: StoreDep) -> dict:
    conn = store.conn
    row = _package_or_404(conn, version)
    out = []
    for name, r in cim_library.models(conn, version).items():
        m = model_from_dict(r["definition"])
        roots = sorted(n for n, d in m.datasets.items() if d.parent is None)
        root_fields = {f: d for rt in roots for f, d in m.datasets[rt].fields.items()}
        out.append(
            {
                "model": name,
                "sha256": r["sha256"],
                "roots": roots,
                "datasets": len(m.datasets),
                "fields": len(root_fields),
                "required": sum(1 for d in root_fields.values() if d.recommended),
                "tags": sorted({t for rt in roots for t in m.datasets[rt].tags}),
            }
        )
    envs = _installed(conn)
    return {
        **cim_library.package_summary(row),
        "installed_in": [_env_ref(e) for e in envs if e["version"] == version],
        "modified_in": _modified_count(conn, version),
        "data_models": out,
    }


@router.get("/cim/library/{version}/models/{model}")
def get_library_model(
    version: CimVersionPath, model: ModelPath, _: Viewer, store: StoreDep
) -> dict:
    _package_or_404(store.conn, version)
    r = cim_library.models(store.conn, version).get(model)
    if r is None:
        raise HTTPException(404, f"Splunk_SA_CIM {version} has no data model {model}.")
    m = model_from_dict(r["definition"])

    def origin(ds, f: str) -> str | None:
        """The topmost ancestor that has the field (where it is defined), if not ds itself."""
        found, parent = None, ds.parent
        while parent and f in m.datasets[parent].fields:
            found, parent = parent, m.datasets[parent].parent
        return found

    datasets = []
    for name, ds in m.datasets.items():
        root = ds.parent is None
        datasets.append(
            {
                "name": name,
                "parent": ds.parent,
                "constraint": ds.constraint,
                "tags": ds.tags,
                "own_tags": tags_of(ds.constraint),
                "fields": [
                    {
                        "name": f,
                        "type": d.type,
                        "required": root and d.recommended,
                        "recommended": d.recommended,
                        "expected_values": d.expected_values,
                        "description": d.description,
                        "inherited_from": origin(ds, f),
                    }
                    for f, d in ds.fields.items()
                ],
            }
        )
    roots = [d for d in datasets if d["parent"] is None]
    return {
        "version": version,
        "model": model,
        "sha256": r["sha256"],
        "datasets": roots + [d for d in datasets if d["parent"] is not None],
    }


# --- an environment's CIM ----------------------------------------------------------------------


@router.get("/environments/{eid}/cim")
def get_env_cim(eid: EnvPath, _: Viewer, request: Request, store: StoreDep) -> dict:
    try:
        return cim_library.env_status(store.conn, request.app.state.environ, eid)
    except es.Refused as e:
        raise HTTPException(e.status, e.message) from None


class EnvCimBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    installed_version: CimVersion | None = None
    use_modified: bool | None = None


@router.put("/environments/{eid}/cim")
def put_env_cim(
    eid: EnvPath, body: EnvCimBody, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    conn = store.conn
    with _write(request, store, who, "environment_cim_update", environment=eid) as d:
        es.environment(conn, eid)  # 404 for an unknown environment
        d["fields"] = sorted(body.model_fields_set)
        if body.installed_version is not None:
            if problem := cim_unaccepted(body.installed_version):
                raise HTTPException(422, problem)
            cim_library.set_installed(conn, eid, body.installed_version, who.username)
            d["installed_version"] = body.installed_version
        if body.use_modified is not None:
            if body.use_modified:
                status = cim_library.env_status(conn, request.app.state.environ, eid)
                modified = [
                    m["model"]
                    for m in status["local_changes"]["models"]
                    if m["result"] == "modified"
                ]
                if not modified:
                    raise HTTPException(409, f"No data model is modified in {eid}.")
                d["modified"] = modified[:50]
            cim_library.set_use_modified(conn, eid, body.use_modified, who.username)
            d["use_modified"] = body.use_modified
    return cim_library.env_status(conn, request.app.state.environ, eid)


class _NodeReader:
    """installed_cim_version / datamodels over one node's read-only REST session."""

    def __init__(self, session: connectivity.Session):
        self.session = session

    def installed_cim_version(self) -> str | None:
        status, data = self.session.get(f"apps/local/{cim_library.APP}")
        if status == 404:
            return None
        if status != 200 or not data:
            raise SplunkError(f"HTTP {status}")
        try:
            version = str(data["entry"][0]["content"].get("version", ""))
        except (KeyError, IndexError, TypeError, AttributeError):
            return None
        return version if CIM_VERSION.fullmatch(version) else None

    def datamodels(self) -> dict[str, dict | None]:
        # shortcut: one GET capped at connectivity.MAX_BODY (2 MB); a larger answer is a read
        # error on the tab. Upgrade to one GET per model if real environments exceed it (Q21).
        status, data = self.session.get("datamodel/model")
        if status != 200 or not data:
            raise SplunkError(f"HTTP {status}")
        out: dict[str, dict | None] = {}
        for entry in (data.get("entry") or [])[:500]:
            name = entry.get("name") if isinstance(entry, dict) else None
            if not isinstance(name, str) or not DM_NAME.fullmatch(name):
                continue
            content = entry.get("content") or {}
            raw = content.get("description") or content.get("eai:data")
            try:
                parsed = parse_json(raw, max_depth=64) if isinstance(raw, str) else None
            except UnsafeInput:
                parsed = None
            out[name] = parsed if isinstance(parsed, dict) else None
        return out


def lab_client(request: Request):
    """The sandbox lab's Splunk client (replaced in tests)."""
    return SplunkClient(request.app.state.settings)


def _read_node(request: Request, store, env: dict, by: str) -> dict:
    """check_local_changes over the first search node with a search token, its token opened
    only in that node's own scope."""
    conn = store.conn
    for n in es.nodes(conn, env["id"]):
        cred = es.credential(conn, env["id"], str(n["id"]), "search_token")
        if not (set(n["roles"]) & SEARCH_ROLES) or not n["management_url"] or cred is None:
            continue
        try:
            url = net.check_url(n["management_url"])
        except net.UnsafeUrl as e:
            raise HTTPException(422, f"management URL refused: {str(e)[:200]}") from None
        vault, scope = _vault(request, store), es.node_scope(n)
        with ExitStack() as stack:
            ca = (
                stack.enter_context(vault.use(n["ca_secret_id"], scope)).text()
                if n["ca_secret_id"]
                else None
            )
            token = stack.enter_context(vault.use(cred["secret_id"], scope)).text()
            transport = connectivity.Transport()
            transport.start()
            steps: list = []
            session = connectivity.connect(url, token, n["verify_tls"], ca, transport, steps)
            if session is None:
                failed = steps[-1] if steps else {}
                raise HTTPException(
                    502, f"Couldn't reach {n['host']}: {str(failed.get('detail', ''))[:200]}"
                )
            return cim_library.check_local_changes(conn, env["id"], _NodeReader(session), by)
    raise HTTPException(409, "No search node with a search token in this environment.")


@router.post("/environments/{eid}/cim/refresh")
def refresh_env_cim(eid: EnvPath, who: AdminSession, request: Request, store: StoreDep) -> dict:
    """Read the installed version and every data model from the environment (read account)."""
    conn = store.conn
    with _write(request, store, who, "environment_cim_refresh", environment=eid) as d:
        env = es.environment(conn, eid)
        if not env["connected"]:
            raise HTTPException(
                409, f"{eid} is handoff-only: Parsemaxxing does not connect. Enter the version."
            )
        if eid == LAB:
            result = cim_library.check_local_changes(conn, eid, lab_client(request), who.username)
        else:
            result = _read_node(request, store, env, who.username)
        d |= {"installed_version": result["installed_version"], "models": result["models"]}
        d["read_error"] = bool(result["read_error"])
    return {"read": result, **cim_library.env_status(conn, request.app.state.environ, eid)}


class InstallBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: CimVersion | None = None
    # The stored package's SHA-256, which the admin compared with Splunkbase's published
    # checksum: an installed package runs as code on the sandbox (appsec P17c-M2).
    confirm_sha256: Annotated[str, Field(pattern=SHA_RE)]


@router.post("/environments/{eid}/cim/install")
def install_env_cim(
    eid: EnvPath, body: InstallBody, who: AdminSession, request: Request, store: StoreDep
) -> dict:
    """A sandbox: install the chosen library version. A production environment: install its
    own installed version on its sandbox. Only the sandbox lab can be written today."""
    conn = store.conn
    with _write(request, store, who, "environment_cim_install", environment=eid) as d:
        env = es.environment(conn, eid)
        if env["kind"] == "sandbox":
            target, version = eid, body.version
            if version is None:
                raise HTTPException(422, "Choose the CIM version to install.")
        else:
            target = env["sandbox_id"]
            version, _ = cim_library.installed_version(conn, env)
            if version is None:
                raise HTTPException(409, f"The CIM version of {eid} is unknown.")
            if body.version is not None and body.version != version:
                raise HTTPException(422, f"{eid} runs Splunk_SA_CIM {version}.")
        d |= {"target": target, "version": version, "confirm_sha256": body.confirm_sha256}
        if target != LAB:
            raise HTTPException(409, f"This run cannot start: {es.SANDBOX_ONLY}.")
        row = cim_library.package_row(conn, version)
        if row is not None and row["sha256"] != body.confirm_sha256:
            raise HTTPException(
                409,
                f"confirm_sha256 is not the SHA-256 of Splunk_SA_CIM {version} in the library "
                f"({row['sha256'][:12]}…); compare it with Splunkbase's checksum.",
            )
        d["sha256"] = row["sha256"] if row else None
        settings = request.app.state.settings
        try:
            result = cim_library.install_on_sandbox(
                conn,
                _store(request),
                target,
                lab_client(request),
                version,
                who.username,
                settings.packages_dir,
            )
        except IntegrityError:
            # every store read that fails its hash: a ledger event and an audit alert
            detail = {"environment": target, "version": version, "sha256": d.get("sha256")}
            store.platform_event("integrity_failed", {"kind": "cim_package", **detail})
            _audit(request, store, who, "cim_integrity_failed", "failure", **detail)
            raise HTTPException(409, "integrity failed") from None
        except MissingPackage:
            raise HTTPException(409, "package missing") from None
        except (SplunkError, CimPackageRefused, ValueError, OSError) as e:  # may name paths
            log.warning("CIM install refused: %s", type(e).__name__)
            raise HTTPException(
                502, f"{target} was not changed, or the change didn't finish."
            ) from None
        d["installed"] = result["installed_version"]
    return {"install": result, **cim_library.env_status(conn, request.app.state.environ, target)}


# --- spec bundles ------------------------------------------------------------------------------


def _splunk_versions(conn) -> dict[str, list[dict]]:
    """Splunk version -> environments running it (nodes, else the environment's own value)."""
    out: dict[str, dict[str, dict]] = {}
    for r in conn.execute(
        "SELECT DISTINCT e.id, e.name, e.kind, coalesce(n.splunk_version, e.splunk_version) AS v"
        " FROM environments e LEFT JOIN nodes n ON n.environment_id = e.id"
    ).fetchall():
        if r["v"] and re.fullmatch(SPLUNK_VERSION_RE, r["v"]):
            out.setdefault(r["v"], {})[r["id"]] = _env_ref(r)
    return {v: sorted(e.values(), key=lambda x: x["id"]) for v, e in out.items()}


@router.get("/specs")
def list_specs(_: Viewer, store: StoreDep, limit: Limit = 200) -> dict:
    conn = store.conn
    used = _splunk_versions(conn)
    bundles = specs.bundles(conn)
    have = {b["version"] for b in bundles}
    return {
        "bundles": [{**b, "used_by": used.get(b["version"], [])} for b in bundles[:limit]],
        "missing": [
            {"version": v, "status": "missing", "used_by": envs}
            for v, envs in sorted(used.items(), key=lambda kv: specs._semver(kv[0]), reverse=True)
            if v not in have
        ],
    }


def _bundle_result(request, store, who, event: str, make, **detail):
    try:
        result = make()
    except SpecRefused as e:
        reason, _ = _reason(str(e))
        _audit(request, store, who, event, "failure", reason=reason, **detail)
        return _refused(request, str(e))
    except specs.BundleConflict as e:
        _audit(request, store, who, event, "failure", reason="version_conflict", version=e.version)
        return _refused(request, str(e), 409, reason="version_conflict", sha256=e.sha256)
    except specs.VersionMismatch as e:
        _audit(request, store, who, event, "failure", reason="version_mismatch", version=e.version)
        return _refused(
            request,
            str(e),
            409,
            reason="version_mismatch",
            version=e.version,
            expected_version=e.expected,
        )
    _audit(request, store, who, event, version=result["version"], created=result["created"])
    return {**result, "used_by": _splunk_versions(store.conn).get(result["version"], [])}


@router.post("/specs", status_code=201, response_model=None)
def upload_specs(
    who: AdminSession,
    request: Request,
    store: StoreDep,
    file: Annotated[UploadFile, File()],
    expected_version: Annotated[str | None, Form(pattern=SPLUNK_VERSION_RE, max_length=20)] = None,
    confirm_mismatch: Annotated[bool, Form()] = False,
) -> dict | JSONResponse:
    """A plain route: parsing runs in the threadpool, never on the event loop. A bundle for
    another version than `expected_version` is refused (409 version_mismatch, nothing saved)
    unless the admin confirmed it with `confirm_mismatch`."""
    data = _read_upload(file)
    expect = None if confirm_mismatch else expected_version
    out = _bundle_result(
        request,
        store,
        who,
        "spec_upload",
        lambda: specs.upload_bundle(store.conn, data, who.username, expected_version=expect),
        size=len(data),
    )
    if isinstance(out, dict):
        out["expected_version"] = expected_version
        out["matches_expected"] = (
            None if expected_version is None else expected_version == out["version"]
        )
    return out


@router.post("/specs/collect", response_model=None)
def collect_specs(who: AdminSession, request: Request, store: StoreDep) -> dict | JSONResponse:
    """Collect from the sandbox lab's read-only mounted Splunk files."""
    try:
        archive = specs.collect_archive(config.splunk_specs_dir())
    except specs.MountMissing:
        _audit(request, store, who, "spec_collect", "failure", reason="mount_missing")
        raise HTTPException(
            409, "The engine can't read lab's Splunk files: the read-only mount isn't set up."
        ) from None
    except (SpecRefused, OSError) as e:
        _audit(request, store, who, "spec_collect", "failure", reason=type(e).__name__)
        raise HTTPException(422, "The sandbox's spec files could not be read.") from None
    return _bundle_result(
        request,
        store,
        who,
        "spec_collect",
        lambda: specs.upload_bundle(store.conn, archive, who.username, source="sandbox"),
        environment=LAB,
    )
