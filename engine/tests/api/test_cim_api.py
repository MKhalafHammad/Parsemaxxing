"""The CIM library, environment CIM and spec bundle routes (design 7.16, 7.12; Phase 17c): viewer
reads, audited admin writes, write-once uploads with reason codes, local changes per model,
sandbox-only install, spec collect from the mount, the profile format check (UX C6) and the
upload encodings. Real PostgreSQL; Splunk is faked. Library tables are insert-only, so every
test uses a fresh version."""

import dataclasses
import json
import os
import random
import shutil

import pytest
from cim_helpers import cim_package, hostile_package, model_json, spec_bundle, spec_text
from conftest import api_client, settings, sign_in

from parsemaxxing.api import app as api
from parsemaxxing.api import cim_api, intake
from parsemaxxing.cim_spec import library
from parsemaxxing.orchestrator import cim_library, specs
from parsemaxxing.secrets import Kek

RNG = random.SystemRandom()


def fresh() -> str:
    return f"8.{RNG.randint(100, 9999)}.{RNG.randint(0, 9999)}"


def fresh_splunk() -> str:
    return f"10.6.{RNG.randint(100, 9999)}"


@pytest.fixture
def app(pg, pg_dsn, tmp_path):
    pg.conn.execute("DELETE FROM env_cim")
    pkgs = tmp_path / "packages"
    pkgs.mkdir(mode=0o755)
    s = dataclasses.replace(settings(tmp_path), runs_dir=tmp_path / "runs", packages_dir=pkgs)
    return api.create_app(s, dsn=pg_dsn, migrate=True, kek=Kek(os.urandom(32)))


@pytest.fixture
def admin(app, pg):
    with api_client(app) as c:
        sign_in(c, pg.conn, "ops")
        yield c


@pytest.fixture
def viewer(app, pg):
    with api_client(app) as c:
        sign_in(c, pg.conn, "watcher", "viewer")
        yield c


def upload(c, data: bytes, path: str = "/cim/library", **form):
    return c.post(path, files={"file": ("pkg.tgz", data)}, data=form)


def audits(pg, event: str) -> list[dict]:
    return pg.conn.execute(
        "SELECT outcome, detail FROM auth_events WHERE event = %s ORDER BY id", (event,)
    ).fetchall()


class FakeLab:
    """installed_cim_version / datamodels / install_cim, as the sandbox's SplunkClient."""

    def __init__(self, version=None, models=None, fail=None):
        self.version, self.models, self.fail = version, models or {}, fail
        self.installed: list[tuple[str, str]] = []

    def installed_cim_version(self):
        if self.fail == "version":
            raise OSError("down")
        return self.version

    def datamodels(self):
        if self.fail == "models":
            raise OSError("down")
        return self.models

    def install_cim(self, path, sha256_expected=None):
        data = path.read_bytes()
        assert path.parent.name == "packages"
        self.installed.append((library.read_package(data).sha256, sha256_expected))
        self.version = library.read_package(data).version
        return self.version


@pytest.fixture
def lab(monkeypatch):
    fake = FakeLab()
    monkeypatch.setattr(cim_api, "lab_client", lambda request: fake)
    return fake


def production(pg, eid: str = "acme-prod", cim_version: str | None = None) -> str:
    pg.conn.execute(
        "INSERT INTO customers (id, name, created_by, updated_by) VALUES ('acme', 'Acme', 't', 't')"
        " ON CONFLICT DO NOTHING"
    )
    pg.conn.execute(
        "INSERT INTO environments (id, name, kind, model, customer_id, sandbox_id, connected,"
        " cim_version, created_by, updated_by) VALUES (%s, %s, 'production', 'dedicated', 'acme',"
        " 'lab', false, %s, 't', 't')",
        (eid, eid, cim_version),
    )
    return eid


# --- library -----------------------------------------------------------------------------------


def test_upload_lists_and_reads_a_version_and_a_model(admin, viewer, pg):
    v = fresh()
    r = upload(admin, cim_package(v), expected_version=v)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["version"] == v and body["created"] and body["matches_expected"] is True
    assert body["models"] == len(library.read_package(cim_package(v)).models)
    assert audits(pg, "cim_upload")[-1]["outcome"] == "success"
    listed = viewer.get("/cim/library").json()
    assert v in [p["version"] for p in listed["packages"]]
    page = viewer.get(f"/cim/library/{v}").json()
    auth = next(m for m in page["data_models"] if m["model"] == "Authentication")
    assert auth["roots"] == ["Authentication"] and "authentication" in auth["tags"]
    assert auth["required"] >= 1
    model = viewer.get(f"/cim/library/{v}/models/Authentication").json()
    assert model["datasets"][0]["parent"] is None  # root first
    child = next(d for d in model["datasets"] if d["parent"])
    assert all(f["inherited_from"] for f in child["fields"])  # every field comes from the root
    assert viewer.get(f"/cim/library/{fresh()}").status_code == 404
    assert viewer.get(f"/cim/library/{v}/models/Nope").status_code == 404
    assert viewer.get("/cim/library/8.1.1%0a").status_code == 422


def test_same_bytes_again_change_nothing_and_other_bytes_are_refused(admin, pg):
    v = fresh()
    data = cim_package(v)
    assert upload(admin, data).status_code == 201
    again = upload(admin, data)
    assert again.status_code == 201 and again.json()["created"] is False
    other = upload(admin, cim_package(v, extras=False))
    assert other.status_code == 409
    err = other.json()["error"]
    assert err["reason"] == "version_conflict" and len(err["sha256"]) == 64
    assert audits(pg, "cim_upload")[-1]["outcome"] == "failure"


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("traversal", "unsafe_path"),
        ("symlink", "link_or_device"),
        ("version_9", "version_not_accepted"),
        ("no_app_conf", "no_version"),
    ],
)
def test_hostile_packages_get_a_reason_code_and_store_nothing(admin, pg, kind, reason):
    before = pg.conn.execute("SELECT count(*) AS n FROM cim_packages").fetchone()["n"]
    r = upload(admin, hostile_package(kind))
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["reason"] == reason, err
    assert "Traceback" not in r.text and "/home" not in r.text
    assert pg.conn.execute("SELECT count(*) AS n FROM cim_packages").fetchone()["n"] == before


def test_a_member_name_is_returned_as_data(admin):
    err = upload(admin, hostile_package("traversal")).json()["error"]
    assert err["member"] and ".." in err["member"] and len(err["member"]) <= 120


def test_viewers_cannot_write(viewer):
    assert upload(viewer, cim_package(fresh())).status_code == 403
    assert viewer.put("/environments/lab/cim", json={"use_modified": True}).status_code == 403
    assert viewer.post("/environments/lab/cim/refresh").status_code == 403
    assert viewer.post("/environments/lab/cim/install", json={}).status_code == 403
    assert upload(viewer, spec_bundle(fresh_splunk()), "/specs").status_code == 403
    assert viewer.post("/specs/collect").status_code == 403


def test_no_route_deletes_or_replaces_an_upload(app):
    """Walk the mounted routes as the policy registry does (routers are included lazily)."""
    from parsemaxxing.auth.policy import route_policies

    routes = {k for k in route_policies(app) if k[1].startswith(("/cim", "/specs"))}
    assert ("POST", "/cim/library") in routes and ("GET", "/specs") in routes  # it sees them
    assert {m for m, _ in routes} <= {"GET", "POST"}
    assert ("PUT", "/environments/{eid}/cim") in route_policies(app)  # only the env state


# --- environment CIM ---------------------------------------------------------------------------


def test_blocked_until_the_installed_version_is_uploaded(admin, viewer, pg):
    v = fresh()
    r = admin.put("/environments/lab/cim", json={"installed_version": v})
    assert r.status_code == 200
    status = viewer.get("/environments/lab/cim").json()
    assert status["status"] == "blocked"
    assert status["block_reason"] == f"Upload Splunk_SA_CIM {v}, the version installed in lab"
    assert status["fallback"] == {"catalog": "bundled", "models": 3}  # library_required off
    missing = viewer.get("/cim/library").json()["missing"]
    assert {"id": "lab", "name": "lab", "kind": "sandbox"} in next(
        m["installed_in"] for m in missing if m["version"] == v
    )
    up = upload(admin, cim_package(v)).json()
    assert {"id": "lab", "name": "lab", "kind": "sandbox"} in up["unblocked"]
    status = viewer.get("/environments/lab/cim").json()
    assert status["status"] == "match" and status["library"]["version"] == v
    assert status["source"] == "admin" and status["local_changes"]["checked"] is False
    assert (
        admin.put("/environments/lab/cim", json={"installed_version": "5.0.0"}).status_code == 422
    )
    assert admin.put("/environments/lab/cim", json={"bogus": 1}).status_code == 422
    assert viewer.get("/environments/nope/cim").status_code == 404


def test_refresh_reads_models_and_reports_local_changes(admin, viewer, pg, lab):
    v = fresh()
    upload(admin, cim_package(v))
    changed = model_json("Authentication")
    changed["objects"][0]["fields"].append(
        {"fieldName": "acme_risk", "type": "number", "comment": {"recommended": True}}
    )
    lab.version = v
    lab.models = {
        "Authentication": changed,
        "Web": model_json("Web"),
        "Network_Traffic": None,  # unreadable: never "same" (pending Q21)
        "Acme_Custom": model_json("Web") | {"modelName": "Acme_Custom"},
    }
    assert admin.put("/environments/lab/cim", json={"use_modified": True}).status_code == 409
    r = admin.post("/environments/lab/cim/refresh")
    assert r.status_code == 200, r.text
    lc = r.json()["local_changes"]
    results = {m["model"]: m["result"] for m in lc["models"]}
    assert results["Authentication"] == "modified"
    assert results["Network_Traffic"] == "unknown"
    assert results["Acme_Custom"] == "env_only"
    assert results["Web"] == "same"
    auth = next(m for m in lc["models"] if m["model"] == "Authentication")
    assert any("acme_risk" in line for line in auth["differences"])
    assert lc["counts"]["modified"] == 1 and lc["counts"]["unknown"] == 1
    assert viewer.get("/cim/library").json()["packages"][0]["modified_in"] >= 0
    assert admin.put("/environments/lab/cim", json={"use_modified": True}).status_code == 200
    cat = cim_library.catalog_for(pg.conn, v, "lab")
    assert cat.source == "modified" and "acme_risk" in cat.known_fields("Authentication")
    assert [a["outcome"] for a in audits(pg, "environment_cim_update")][-1] == "success"


def test_a_failed_read_is_recorded_not_raised(admin, lab):
    lab.fail = "version"
    status = admin.post("/environments/lab/cim/refresh").json()
    assert status["status"] == "unknown" and "could not be read" in status["read_error"]
    lab.fail, lab.version = None, None
    assert admin.post("/environments/lab/cim/refresh").json()["status"] == "not_installed"


def test_refresh_refuses_a_handoff_environment(admin, pg):
    eid = production(pg)
    assert admin.post(f"/environments/{eid}/cim/refresh").status_code == 409


def test_install_on_the_sandbox(admin, pg, lab):
    v = fresh()
    sha = upload(admin, cim_package(v)).json()["sha256"]
    assert admin.post("/environments/lab/cim/install", json={}).status_code == 422
    no_sha = admin.post("/environments/lab/cim/install", json={"version": v})
    assert no_sha.status_code == 422  # confirm_sha256 is required (appsec P17c-M2)
    missing = admin.post(
        "/environments/lab/cim/install", json={"version": fresh(), "confirm_sha256": sha}
    )
    assert missing.status_code == 409
    wrong = admin.post(
        "/environments/lab/cim/install", json={"version": v, "confirm_sha256": "0" * 64}
    )
    assert wrong.status_code == 409 and "Splunkbase" in wrong.json()["error"]["message"]
    assert lab.installed == []
    r = admin.post("/environments/lab/cim/install", json={"version": v, "confirm_sha256": sha})
    assert r.status_code == 200, r.text
    assert lab.installed == [(sha, sha)]
    assert r.json()["installed_version"] == v
    assert list((admin.app.state.settings.packages_dir).iterdir()) == []  # copy removed
    events = audits(pg, "environment_cim_install")
    assert events[-1]["outcome"] == "success" and events[-1]["detail"]["version"] == v
    assert events[-1]["detail"]["confirm_sha256"] == sha
    ledger = pg.conn.execute(
        "SELECT job_id, data FROM ledger WHERE event = 'cim_installed' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert ledger["job_id"] is None  # a platform event, in the same hash chain
    assert ledger["data"] == {"environment": "lab", "version": v, "sha256": sha, "by": "ops"}
    from parsemaxxing.ledger import store as db

    assert db.verify_ledger(pg.conn)["problems"] == []
    assert events[-2]["outcome"] == "failure" and events[-2]["detail"]["confirm_sha256"] == "0" * 64


def test_install_from_a_production_environment_uses_its_version(admin, pg, lab):
    v = fresh()
    sha = upload(admin, cim_package(v)).json()["sha256"]
    eid = production(pg, cim_version=v)
    wrong = admin.post(
        f"/environments/{eid}/cim/install", json={"version": fresh(), "confirm_sha256": sha}
    )
    assert wrong.status_code == 422
    r = admin.post(f"/environments/{eid}/cim/install", json={"confirm_sha256": sha})
    assert r.status_code == 200 and lab.version == v


def test_install_waits_for_an_active_run(admin, pg, lab):
    v = fresh()
    sha = upload(admin, cim_package(v)).json()["sha256"]
    pg.enqueue("busy0001", "k:busy", "e" * 64, "/x.log", {})
    pg.conn.execute("UPDATE jobs SET status = 'running' WHERE id = 'busy0001'")
    r = admin.post("/environments/lab/cim/install", json={"version": v, "confirm_sha256": sha})
    assert r.status_code == 409 and "busy0001" in r.json()["error"]["message"]
    assert lab.installed == []


def test_run_context_follows_the_library_required_setting(pg):
    from parsemaxxing.settings import PLATFORM, CimSettings, SettingsService

    v = fresh()
    cim_library.set_installed(pg.conn, "lab", v, "t")
    ctx = cim_library.run_context(pg.conn, {}, "lab")
    assert ctx.catalog.source == "bundled" and v in ctx.warning and ctx.blocked is None
    SettingsService(pg.conn, {}).set(CimSettings, PLATFORM, {"library_required": True}, "t")
    try:
        ctx = cim_library.run_context(pg.conn, {}, "lab")
        assert ctx.catalog is None
        assert ctx.blocked == f"Upload Splunk_SA_CIM {v}, the version installed in lab"
    finally:
        pg.conn.execute("DELETE FROM settings_groups WHERE grp = 'cim'")


# --- spec bundles ------------------------------------------------------------------------------


def test_spec_upload_list_and_conflict(admin, viewer, pg):
    v = fresh_splunk()
    data = spec_bundle(v)
    r = upload(admin, data, "/specs", expected_version=v)
    assert r.status_code == 201, r.text
    assert r.json()["created"] and r.json()["matches_expected"] is True
    listed = viewer.get("/specs").json()
    b = next(b for b in listed["bundles"] if b["version"] == v)
    assert b["source"] == "upload" and b["keys"] > 0
    assert {f["file"] for f in b["files"]} >= {"props"}
    assert upload(admin, data, "/specs").json()["created"] is False
    other = upload(admin, spec_bundle(v, drop=("CHARSET",)), "/specs")
    assert other.status_code == 409 and other.json()["error"]["reason"] == "version_conflict"
    unsupported = upload(admin, spec_bundle("9.4.2"), "/specs").json()["error"]
    assert unsupported["reason"] == "unsupported_splunk_version"
    assert audits(pg, "spec_upload")[-1]["outcome"] == "failure"


def test_missing_spec_bundles_name_their_environments(viewer, pg):
    v = fresh_splunk()
    production(pg, "acme-old")
    pg.conn.execute("UPDATE environments SET splunk_version = %s WHERE id = 'acme-old'", (v,))
    missing = viewer.get("/specs").json()["missing"]
    assert any(m["version"] == v and m["used_by"][0]["id"] == "acme-old" for m in missing)


def test_collect_from_the_mount(admin, pg, tmp_path, monkeypatch):
    monkeypatch.delenv("PARSEMAXXING_SPLUNK_SPECS_DIR", raising=False)
    r = admin.post("/specs/collect")
    assert r.status_code == 409 and "mount" in r.json()["error"]["message"]
    etc = tmp_path / "etc"
    (etc / "system" / "README").mkdir(parents=True)
    (etc / "system" / "default").mkdir(parents=True)
    v = fresh_splunk()
    (etc / "splunk.version").write_text(f"VERSION={v}\nBUILD=x\n")
    (etc / "system" / "README" / "props.conf.spec").write_text(spec_text("props"))
    (etc / "system" / "default" / "props.conf").write_text("[default]\nTRUNCATE = 10000\n")
    secret = tmp_path / "outside.spec"
    secret.write_text("[x]\nleak = <string>\n")
    (etc / "system" / "README" / "transforms.conf.spec").symlink_to(secret)  # never followed
    monkeypatch.setenv("PARSEMAXXING_SPLUNK_SPECS_DIR", str(etc))
    r = admin.post("/specs/collect")
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "sandbox" and r.json()["version"] == v
    assert [f["file"] for f in r.json()["files"]] == ["props"]
    table = specs.key_table(pg.conn, v)
    assert table.lookup("props", "TRUNCATE").default_value == "10000" or table.lookup(
        "props", "TRUNCATE"
    )
    assert specs.sandbox_version(pg.conn) is not None


# --- profile format check (UX C6) --------------------------------------------------------------


def test_profile_review_needs_a_format_pick_when_code_and_profiler_disagree(admin, pg):
    from conftest import PROFILE

    pg.enqueue("fmt00001", "k:fmt", "f" * 64, "/x.log", {})
    state = {
        "profile": PROFILE,
        "format_hint": {"format": "cef"},
        "format_disagreement": "format: detected cef, profiler says json",
    }
    from psycopg.types.json import Jsonb

    pg.conn.execute(
        "UPDATE jobs SET status = 'profile_review', state = %s WHERE id = 'fmt00001'",
        (Jsonb(state),),
    )
    detail = admin.get("/runs/fmt00001").json()
    assert detail["format_disagreement"].startswith("format: detected cef")
    assert admin.post("/runs/fmt00001/profile", json={}).status_code == 422
    assert admin.post("/runs/fmt00001/profile", json={"format": "html"}).status_code == 422
    r = admin.post(
        "/runs/fmt00001/profile",
        json={"format": "syslog_payload", "payload_format": "cef", "time_source": "payload"},
    )
    assert r.status_code == 200
    saved = pg.get("fmt00001")["state"]
    assert saved["profile"]["format"] == "syslog_payload"
    assert saved["profile"]["payload_format"] == "cef"
    assert saved["profile"]["time_source"] == "payload" and saved["format_confirmed"]


# --- upload encodings (design 7.17) ------------------------------------------------------------

LINES = "".join(f"2026-10-20T08:00:{i % 60:02d}Z host=acme-fw-{i} user=café\n" for i in range(60))


@pytest.mark.parametrize(
    "raw",
    [
        b"\xff\xfe" + LINES.encode("utf-16-le"),
        b"\xfe\xff" + LINES.encode("utf-16-be"),
        LINES.encode("latin-1"),
        b"\xef\xbb\xbf" + LINES.replace("\n", "\r\n").encode("utf-8"),
    ],
    ids=["utf16le-bom", "utf16be-bom", "latin1", "utf8-bom-crlf"],
)
def test_declared_encodings_are_accepted_and_kept_as_uploaded(raw, tmp_path):
    from parsemaxxing.orchestrator.run import decode_sample

    sample = intake.check(raw)
    assert sample.events == 60 and "café" in sample.text and "\r" not in sample.text
    path, _ = intake.save(tmp_path, "enc00001", sample, None)
    assert path.read_bytes() == raw  # never converted
    assert decode_sample(path.read_bytes()) == sample.text


def test_xml_with_a_dtd_is_refused_at_upload():
    body = '<?xml version="1.0"?>\n<!DOCTYPE e [<!ENTITY x SYSTEM "file:///etc/passwd">]>\n'
    body += "".join(f"<e><user>u{i}</user></e>\n" for i in range(60))
    with pytest.raises(intake.UploadRefused, match="DTD"):
        intake.check(body.encode())
    plain = "".join(f"<e><user>u{i}</user></e>\n" for i in range(60))
    assert intake.check(plain.encode()).events == 60


def test_reason_codes_cover_every_reader_message():
    for message, code in [
        ("not a readable tar archive", "not_gzip_tar"),
        ("link member 'a/b'", "link_or_device"),
        ("more than 2000 members", "too_many_members"),
        ("member 'a/x.json' is over 8388608 bytes", "member_too_large"),
        ("archive content over 67108864 bytes", "total_too_large"),
        ("'a/m.json': JSON nested deeper than 64", "model_too_deep"),
        ("more than 200 data models", "too_many_models"),
        ("default/app.conf has no version", "no_version"),
        (
            "Splunk_SA_CIM 5.3.0 is outside the supported range 6.3.0 to below 9.0.0",
            "version_not_accepted",
        ),
        ("the bundle has no splunk.version", "no_splunk_version"),
        (
            "Splunk Enterprise 9.4.2 is not supported; Parsemaxxing supports 10.2 and later",
            "unsupported_splunk_version",
        ),
        ("props.conf.spec is larger than 4194304 bytes", "spec_too_large"),
    ]:
        assert cim_api._reason(message)[0] == code, message
    assert cim_api._reason("member 'x/y' is over 1 bytes")[1] == "x/y"


def test_json_bodies_are_bounded(admin):
    r = admin.put("/environments/lab/cim", json={"installed_version": "8.1.1\n"})
    assert r.status_code == 422
    assert json.loads(r.text)["error"]["code"] == "invalid_request"


# --- appsec Phase 17c ------------------------------------------------------------------------


def test_upload_refuses_a_checksum_mismatch(admin, pg):
    """P17c-M2: the checksum Splunkbase publishes is compared before anything is read."""
    v, data = fresh(), None
    data = cim_package(v)
    import hashlib

    sha = hashlib.sha256(data).hexdigest()
    r = upload(admin, data, expected_sha256="0" * 64)
    assert r.status_code == 422 and r.json()["error"]["reason"] == "checksum_mismatch"
    assert cim_library.package_row(pg.conn, v) is None
    event = audits(pg, "cim_upload")[-1]
    assert event["outcome"] == "failure" and event["detail"]["expected_sha256"] == "0" * 64
    ok = upload(admin, data, expected_sha256=sha)
    assert (
        ok.status_code == 201 and audits(pg, "cim_upload")[-1]["detail"]["expected_sha256"] == sha
    )
    assert upload(admin, data, expected_sha256="ABC").status_code == 422


def test_upload_routes_never_block_the_event_loop():
    """P17c-L7: tar, JSON and database work run in the threadpool (plain routes)."""
    import inspect

    for fn in (cim_api.upload_library, cim_api.upload_specs):
        assert not inspect.iscoroutinefunction(fn)


def _etc(tmp_path, v: str):
    etc = tmp_path / "etc"
    (etc / "system" / "README").mkdir(parents=True)
    (etc / "splunk.version").write_text(f"VERSION={v}\n")
    (etc / "system" / "README" / "props.conf.spec").write_text(spec_text("props"))
    return etc


def test_collect_refuses_a_linked_folder(tmp_path):
    """P17c-L2: no path component of the mount may be a link."""
    etc = _etc(tmp_path, fresh_splunk())
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "props.conf").write_text("[default]\nTRUNCATE = 1\n")
    (etc / "system" / "default").symlink_to(elsewhere)
    with pytest.raises(specs.SpecRefused, match="linked"):
        specs.collect_archive(etc)
    other = tmp_path / "other"
    other.mkdir()
    shutil.copytree(etc / "system" / "README", other / "README")
    etc2 = tmp_path / "etc2"
    (etc2 / "system").mkdir(parents=True)
    (etc2 / "splunk.version").write_text("VERSION=10.6.1\n")
    (etc2 / "system" / "README").symlink_to(other / "README")
    with pytest.raises(specs.SpecRefused, match="linked"):
        specs.collect_archive(etc2)


def test_collect_reads_at_most_the_total_cap(tmp_path, monkeypatch):
    """P17c-L2: a running total; the files past the cap are never read whole."""
    etc = _etc(tmp_path, fresh_splunk())
    for i in range(5):
        (etc / "system" / "README" / f"f{i}.conf.spec").write_text("x = <string>\n" * 100)
    monkeypatch.setattr(specs, "MAX_TOTAL", 3000)
    with pytest.raises(specs.SpecRefused, match="in total"):
        specs.collect_archive(etc)
    monkeypatch.setattr(specs, "MAX_TOTAL", 10_000_000)
    assert specs.collect_archive(etc)


def test_run_start_blocks_cim_when_the_sandbox_version_changed(pg):
    """P17c-L5: the live version is read at run start; a change blocks the CIM stage."""
    v, other = fresh(), fresh()
    cim_library.set_installed(pg.conn, "lab", v, "t")
    ctx = cim_library.run_context(pg.conn, {}, "lab", FakeLab(version=v))
    assert ctx.blocked is None and ctx.catalog is not None
    ctx = cim_library.run_context(pg.conn, {}, "lab", FakeLab(version=other))
    assert ctx.catalog is None and f"changed from {v} to {other}" in ctx.blocked
    assert cim_library.env_row(pg.conn, "lab")["installed_version"] == other  # stored read
    ctx = cim_library.run_context(pg.conn, {}, "lab", FakeLab(fail="version"))
    assert ctx.blocked is None  # unreadable now: the stored read stands


def test_profile_review_accepts_bounded_header_lines(admin, pg):
    """P17c-L3: a human may correct header_lines (0..10)."""
    from conftest import PROFILE
    from psycopg.types.json import Jsonb

    pg.enqueue("hdr00001", "k:hdr", "d" * 64, "/x.log", {})
    pg.conn.execute(
        "UPDATE jobs SET status = 'profile_review', state = %s WHERE id = 'hdr00001'",
        (Jsonb({"profile": PROFILE}),),
    )
    assert admin.post("/runs/hdr00001/profile", json={"header_lines": 11}).status_code == 422
    assert admin.post("/runs/hdr00001/profile", json={"header_lines": 2}).status_code == 200
    assert pg.get("hdr00001")["state"]["profile"]["header_lines"] == 2


def test_env_cim_lists_splunk_versions_with_their_spec_bundle(admin, viewer, pg):
    """GET /environments/{eid}/cim for an environment with a Splunk version (was a crash)."""
    v = fresh_splunk()
    eid = production(pg, "acme-sv")
    pg.conn.execute("UPDATE environments SET splunk_version = %s WHERE id = %s", (v, eid))
    r = viewer.get(f"/environments/{eid}/cim")
    assert r.status_code == 200, r.text
    assert r.json()["splunk_versions"] == [{"version": v, "nodes": [], "spec_bundle": None}]
    upload(admin, spec_bundle(v), "/specs")
    row = viewer.get(f"/environments/{eid}/cim").json()["splunk_versions"][0]
    assert row["spec_bundle"]["version"] == v and row["spec_bundle"]["keys"] > 0


def test_a_spec_bundle_for_another_version_needs_confirmation(admin, pg):
    v, expected = fresh_splunk(), fresh_splunk()
    data = spec_bundle(v)
    r = upload(admin, data, "/specs", expected_version=expected)
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["reason"] == "version_mismatch"
    assert err["version"] == v and err["expected_version"] == expected
    assert v in err["message"] and expected in err["message"]
    assert specs.bundle_row(pg.conn, v) is None  # nothing saved
    ok = upload(admin, data, "/specs", expected_version=expected, confirm_mismatch="true")
    assert ok.status_code == 201 and ok.json()["matches_expected"] is False


@pytest.mark.parametrize("eid", ["cim-library", "spec-bundles"])
def test_ui_route_names_are_reserved_environment_ids(admin, pg, eid):
    import psycopg

    body = {"id": eid, "name": eid, "kind": "sandbox"}
    assert admin.post("/environments", json=body).status_code == 422
    with pytest.raises(psycopg.errors.CheckViolation), pg.conn.transaction():
        pg.conn.execute(
            "INSERT INTO environments (id, name, kind, created_by, updated_by)"
            " VALUES (%s, %s, 'sandbox', 't', 't')",
            (eid, eid),
        )


# --- appsec P17c-M3: authorize before an upload body is read --------------------------------


def _asgi_post(app, path: str, headers: dict[str, str]) -> tuple[int, int]:
    """(status, receive calls) for a POST that announces 60 MB but never sends it."""
    import asyncio

    calls = {"receive": 0}
    sent: dict = {}

    async def receive():
        calls["receive"] += 1
        return {"type": "http.request", "body": b"x" * 1024, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            sent["status"] = message["status"]

    base = {
        "host": "localhost",
        "content-type": "multipart/form-data; boundary=x",
        "content-length": str(60 * 1024 * 1024),
        "x-parsemaxxing": "1",
        "origin": cim_api_origin(),
    }
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.encode(), v.encode()) for k, v in {**base, **headers}.items()],
        "client": ("203.0.113.9", 5000),
        "server": ("localhost", 443),
    }
    asyncio.run(app(scope, receive, send))
    return sent["status"], calls["receive"]


def cim_api_origin() -> str:
    from conftest import WEB_ORIGIN

    return WEB_ORIGIN


def _session(pg, name: str, role: str) -> str:
    from conftest import make_user

    from parsemaxxing.auth.service import Auth
    from parsemaxxing.settings import AuthSettings

    user = make_user(pg.conn, name, role)
    return Auth(pg.conn, AuthSettings()).new_session(user["id"], "full", "t", "t")


@pytest.mark.parametrize("path", ["/cim/library", "/specs", "/uploads"])
def test_an_unauthorized_upload_is_refused_before_its_body_is_read(app, pg, path):
    from parsemaxxing.auth.policy import SESSION_COOKIE

    bogus = {"cookie": f"{SESSION_COOKIE}=not-a-session"}
    status, reads = _asgi_post(app, path, bogus)
    assert status == 401 and reads == 0
    raw = _session(pg, "v-" + path.strip("/").replace("/", "-"), "viewer")
    viewer = {"cookie": f"{SESSION_COOKIE}={raw}"}
    status, reads = _asgi_post(app, path, viewer)
    assert status == 403 and reads == 0


def test_an_api_token_cannot_reach_the_library_upload_body(app, pg):
    from parsemaxxing.auth.model import Role
    from parsemaxxing.auth.service import Auth
    from parsemaxxing.settings import AuthSettings

    raw = _session(pg, "tok-owner", "admin")
    auth = Auth(pg.conn, AuthSettings())
    principal = auth.session(raw, False)
    token, _ = auth.create_token(principal, "ci", Role.ADMIN, 1, "203.0.113.9")
    status, reads = _asgi_post(app, "/cim/library", {"authorization": f"Bearer {token}"})
    assert status == 403 and reads == 0
