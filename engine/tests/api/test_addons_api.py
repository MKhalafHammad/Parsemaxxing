"""Add-on version control (Phase 17b, design 7.15): migration 012, the registry's new metadata
and artifacts, promotion storing its packages, the v1 store migration, the /addons routes
(viewer reads, admin writes, integrity, path checks), the masked regression set and the CLI.
Real PostgreSQL; Splunk is faked."""

import dataclasses
import hashlib
import io
import os
import tarfile

import psycopg
import pytest
from conftest import api_client, make_user, settings, sign_in
from fastapi.testclient import TestClient

from parsemaxxing import cli
from parsemaxxing.api import addons_api
from parsemaxxing.api import app as api
from parsemaxxing.auth.model import Principal, Role
from parsemaxxing.auth.service import Auth
from parsemaxxing.orchestrator import promote, store_migration, update
from parsemaxxing.orchestrator.run import regression_tgz
from parsemaxxing.secrets import Kek
from parsemaxxing.settings import AuthSettings
from parsemaxxing.ta_builder import package
from parsemaxxing.ta_store import PackageStore

APP, ST = "TA-parsemaxxing-acme-firewall", "acme:fw"
OWNER = "own00001"
URL = "http://127.0.0.1:8080"


def confs(owner: str, extra: str = "") -> dict:
    props = {"SHOULD_LINEMERGE": "false", "KV_MODE": "auto", "FIELDALIAS-dest": "dst AS dest"}
    if extra:
        props["FIELDALIAS-src"] = f"{extra} AS src"
    return {
        "props": {ST: props},
        "eventtypes": {f"parsemaxxing_{owner}_traffic": {"search": f"sourcetype={ST}"}},
        "tags": {f"eventtype=parsemaxxing_{owner}_traffic": {"network": "enabled"}},
    }


def job(pg, jid: str, record: dict | None = None) -> str:
    pg.enqueue(jid, f"k:{jid}", hashlib.sha256(jid.encode()).hexdigest(), "/x.log", {})
    if record is not None:
        from psycopg.types.json import Jsonb

        pg.conn.execute("UPDATE jobs SET record = %s WHERE id = %s", (Jsonb(record), jid))
    return jid


def build(tmp_path, version: str, extra: str = "") -> bytes:
    d = tmp_path / "build"
    d.mkdir(mode=0o755, exist_ok=True)
    p = package.build_promoted(d, APP, version, confs(OWNER, extra))
    data = p.path.read_bytes()
    p.path.unlink()
    return data


@pytest.fixture
def root(tmp_path):
    return promote.runs_root(tmp_path / "runs") / "ta-store"  # the runs folder stays private


@pytest.fixture
def three(pg, tmp_path, root):
    """1.0.0 -> 1.1.0 -> 1.2.0, each with its promoted and tested package in the store."""
    store = PackageStore(root)
    out = {}
    for i, (v, extra) in enumerate((("1.0.0", ""), ("1.1.0", "s1"), ("1.2.0", "s2"))):
        data, tested = build(tmp_path, v, extra), f"tested {v}".encode()
        jid = job(pg, OWNER if i == 0 else f"upd0000{i}")
        meta = {"test_sha256": hashlib.sha256(tested).hexdigest(), "approved_by": "ops"}
        sha = hashlib.sha256(data).hexdigest()
        if i == 0:
            rec = {"app": APP, "sourcetype": ST, "vendor": "acme", "product": "firewall"}
            pg.register_ta(
                {**rec, "job": jid}, v, sha, changelog={"summary": "first version"}, **meta
            )
        else:
            prev = ("1.0.0", "1.1.0")[i - 1]
            pg.add_version(APP, prev, v, jid, sha, parent_version=prev, **meta)
        for kind, b in (("promoted", data), ("tested", tested)):
            pg.add_artifact(APP, v, kind, store.put(b), len(b))
        out[v] = data
    return out


@pytest.fixture
def app(pg, pg_dsn, tmp_path):
    s = dataclasses.replace(settings(tmp_path), runs_dir=tmp_path / "runs")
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


class FakeSplunk:
    def __init__(self):
        self.updated = []

    def update_app(self, pkg, expected_version):
        self.updated.append((pkg.sha256, expected_version))


@pytest.fixture
def splunk(monkeypatch):
    fake = FakeSplunk()
    monkeypatch.setattr(addons_api, "SplunkClient", lambda s: fake)
    return fake


# --- migration 012 and the registry ---------------------------------------------------------


def test_artifacts_are_append_only_and_checked(pg, three):
    for sql in (
        "UPDATE ta_artifacts SET size = 1",
        "DELETE FROM ta_artifacts",
        "TRUNCATE ta_artifacts",
        "UPDATE ta_versions SET approved_by = 'x'",
    ):
        with pytest.raises(psycopg.errors.RaiseException), pg.conn.transaction():
            pg.conn.execute(sql)
    with pytest.raises(psycopg.errors.CheckViolation), pg.conn.transaction():
        pg.conn.execute(
            "INSERT INTO ta_artifacts (app, version, kind, sha256, size)"
            " VALUES (%s, '1.0.0', 'other', %s, 1)",
            (APP, "a" * 64),
        )


def test_the_app_role_may_only_read_and_insert_artifacts(pg, three):
    pg.conn.execute("SET ROLE parsemaxxing_app")
    try:
        assert pg.artifacts(APP)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), pg.conn.transaction():
            pg.conn.execute("UPDATE ta_artifacts SET size = 1")
    finally:
        pg.conn.execute("RESET ROLE")


def test_versions_carry_their_metadata_and_artifacts_replay(pg, three):
    rows = {v["version"]: v for v in pg.ta_versions(APP)}
    assert rows["1.1.0"]["parent_version"] == "1.0.0" and rows["1.1.0"]["approved_by"] == "ops"
    assert rows["1.0.0"]["changelog"] == {"summary": "first version"}
    key = pg.artifact(APP, "1.0.0", "promoted")["sha256"]
    assert pg.add_artifact(APP, "1.0.0", "promoted", key, 1) is False  # a replay: no-op
    with pytest.raises(RuntimeError, match="different"):
        pg.add_artifact(APP, "1.0.0", "promoted", "f" * 64, 1)
    with pytest.raises(ValueError, match="unknown version field"):
        pg.add_version(APP, "1.2.0", "1.3.0", OWNER, "a" * 64, evil=1)


# --- promotion stores its packages -----------------------------------------------------------


def test_approval_records_the_principal(tmp_path):
    runs = tmp_path / "runs"
    d = promote.runs_root(runs) / "job00001"
    d.mkdir(mode=0o700)
    (d / "record.json").write_text(
        '{"status": "awaiting_approval", "sha256_test": "%s"}' % ("a" * 64)
    )
    promote.approve(runs, "job00001", "a" * 64, by="ops")
    record = promote.load(runs, "job00001")
    assert record["approved_by"] == "ops" and record["events"][-1]["by"] == "ops"


def test_register_stores_promoted_tested_and_regression(pg, tmp_path, root):
    jid = job(pg, "new00001")
    records = promote.PgRecords(pg.conn, tmp_path / "runs")
    promoted, tested = build(tmp_path, "1.0.0"), b"tested bytes"
    regression = regression_tgz("masked line\n", jid, 1)
    (records.dir(jid) / promote.REGRESSION_FILE).write_bytes(regression)
    record = {
        "job": jid,
        "app": APP,
        "sourcetype": ST,
        "vendor": "acme",
        "product": "firewall",
        "approved_sha256": hashlib.sha256(tested).hexdigest(),
        "approved_by": "ops",
        "masked_regression": {
            "status": "ready",
            "sha256": hashlib.sha256(regression).hexdigest(),
        },
        "approved_masked_sha256": hashlib.sha256(regression).hexdigest(),
    }
    sha = hashlib.sha256(promoted).hexdigest()
    promote._register(records, record, "1.0.0", sha, {"promoted": promoted, "tested": tested})
    arts = {a["kind"]: a["sha256"] for a in pg.artifacts(APP)}
    assert set(arts) == {"promoted", "tested", "regression"}
    assert PackageStore(root).get(arts["promoted"]) == promoted
    (v,) = pg.ta_versions(APP)
    assert (v["approved_by"], v["test_sha256"], v["parent_version"]) == (
        "ops",
        record["approved_sha256"],
        None,
    )
    assert v["changelog"] == {"summary": "first version"}


def test_register_refuses_bytes_with_the_wrong_hash(pg, tmp_path):
    jid = job(pg, "new00002")
    records = promote.PgRecords(pg.conn, tmp_path / "runs")
    record = {"job": jid, "app": APP, "approved_sha256": "a" * 64}
    with pytest.raises(RuntimeError, match="expected hash"):
        promote._register(records, record, "1.0.0", "b" * 64, {"promoted": b"x", "tested": b"y"})
    assert pg.ta(APP) is None


def test_update_changelog_lists_only_changed_rows():
    record = {
        "kind": "update",
        "version_from": "1.0.0",
        "version_to": "1.1.0",
        "changed_keys": ["TIME_FORMAT"],
        "report": {
            "update": {
                "patched": ["index-time"],
                "changes": [{"change": "unchanged", "key": "a"}, {"change": "changed", "key": "b"}],
            }
        },
    }
    out = promote.changelog(record)
    assert out["summary"] == "update 1.0.0 -> 1.1.0" and [r["key"] for r in out["changes"]] == ["b"]


# --- the v1 store migration ------------------------------------------------------------------


def test_v1_migration_stores_reports_and_is_idempotent(pg, tmp_path, root):
    runs = tmp_path / "runs"
    good, bad = build(tmp_path, "1.0.0"), build(tmp_path, "1.1.0", "x")
    tested = b"v1 tested"
    j1 = job(pg, "v1job001", {"sha256_test": hashlib.sha256(tested).hexdigest()})
    j2, j3 = job(pg, "v1job002"), job(pg, "v1job003")
    rec = {"app": APP, "sourcetype": ST, "vendor": "acme", "product": "firewall", "job": j1}
    pg.register_ta(rec, "1.0.0", hashlib.sha256(good).hexdigest())
    pg.add_version(APP, "1.0.0", "1.1.0", j2, "c" * 64)  # its kept file has another hash
    pg.add_version(APP, "1.1.0", "1.2.0", j3, "d" * 64)  # no kept file at all
    for jid, data, name in (
        (j1, good, "promoted.tgz"),
        (j1, tested, "test.tgz"),
        (j2, bad, "promoted.tgz"),
    ):
        d = promote.runs_root(runs) / jid
        d.mkdir(mode=0o700, exist_ok=True)
        (d / name).write_bytes(data)
    out = store_migration.migrate_store(pg.conn, runs, root)
    assert out["counts"] == {"stored": 1, "missing": 1, "mismatch": 1, "already": 0}
    assert {a["kind"] for a in pg.artifacts(APP, "1.0.0")} == {"promoted", "tested"}
    again = store_migration.migrate_store(pg.conn, runs, root)
    assert again["counts"]["already"] == 1 and again["counts"]["stored"] == 0
    rep = store_migration.report(pg.conn)
    assert {r["version"]: r["result"] for r in rep["versions"]} == {
        "1.0.0": "stored",
        "1.1.0": "mismatch",
        "1.2.0": "missing",
    }
    assert rep["last_run"] is not None


# --- the /addons API ------------------------------------------------------------------------


def test_list_versions_and_one_version(viewer, three):
    (a,) = viewer.get("/addons").json()["addons"]
    assert a["current_version"] == "1.2.0" and a["latest_version"] == "1.2.0"
    assert a["integrity"] == "ok" and a["deprecated_count"] == 0 and not a["legacy_name"]
    body = viewer.get(f"/addons/{APP}/versions").json()
    assert [v["version"] for v in body["versions"]] == ["1.2.0", "1.1.0", "1.0.0"]
    assert body["versions"][0]["current"] and body["versions"][0]["regression"] == "none"
    v = viewer.get(f"/addons/{APP}/versions/1.1.0").json()
    assert v["integrity"] == "ok" and v["lineage"] == {"parents": ["1.0.0"], "children": ["1.2.0"]}
    assert {f["path"] for f in v["files"]} >= {"default/props.conf", "default/app.conf"}
    assert viewer.get(f"/addons/{APP}/versions/9.9.9").status_code == 404
    assert viewer.get("/addons/TA-parsemaxxing-acme-nothing/versions").status_code == 404
    assert viewer.get("/addons/Splunk_SA_CIM/versions").status_code == 422


def test_file_viewer_matches_the_file_list_only(viewer, three):
    r = viewer.get(f"/addons/{APP}/versions/1.0.0/files/default/props.conf")
    body = r.json()
    assert r.status_code == 200 and body["kind"] == "conf" and "[acme:fw]" in body["text"]
    for bad in (
        "../../../etc/passwd",
        "%2e%2e/default/props.conf",
        "/default/props.conf",
        f"{APP}/default/props.conf",
    ):
        assert viewer.get(f"/addons/{APP}/versions/1.0.0/files/{bad}").status_code == 404, bad


def test_download_sums_and_audit(viewer, pg, three):
    r = viewer.get(f"/addons/{APP}/versions/1.0.0/download")
    assert r.status_code == 200 and r.content == three["1.0.0"]
    assert r.headers["x-parsemaxxing-sha256"] == hashlib.sha256(r.content).hexdigest()
    assert f'filename="{APP}-1.0.0.tgz"' in r.headers["content-disposition"]
    t = viewer.get(f"/addons/{APP}/versions/1.0.0/download?package=tested")
    assert t.content == b"tested 1.0.0" and "-tested.tgz" in t.headers["content-disposition"]
    sums = viewer.get(f"/addons/{APP}/versions/1.0.0/sha256sums").text.splitlines()
    assert sums[0].endswith(f"  {APP}-1.0.0.tgz") and len(sums) == 2
    assert [e["event"] for e in pg.ta_events(APP, ("downloaded",))] == ["downloaded"] * 2
    assert (
        pg.conn.execute(
            "SELECT count(*) AS n FROM auth_events WHERE event = 'ta_download'"
        ).fetchone()["n"]
        == 2
    )


def test_compare_any_two_in_either_order(viewer, three):
    fwd = viewer.get(f"/addons/{APP}/compare?from=1.0.0&to=1.2.0").json()
    back = viewer.get(f"/addons/{APP}/compare?from=1.2.0&to=1.0.0").json()
    changed = {f["path"] for f in fwd["files"] if f["status"] == "changed"}
    assert "default/props.conf" in changed
    assert {f["path"] for f in back["files"] if f["status"] == "changed"} == changed
    rows = fwd["confs"]["default/props.conf"]
    assert any(r["key"] == "FIELDALIAS-src" and r["status"] == "added" for r in rows)
    one = viewer.get(f"/addons/{APP}/compare?from=1.0.0&to=1.2.0&file=default/props.conf").json()
    assert [f["path"] for f in one["files"]] == ["default/props.conf"]
    assert viewer.get(f"/addons/{APP}/compare?from=1.0.0&to=1.2.0&file=x").status_code == 404


def test_a_tampered_package_is_integrity_failed(viewer, pg, three, root):
    key = pg.artifact(APP, "1.1.0", "promoted")["sha256"]
    path = root / f"{key}.tgz"
    path.chmod(0o644)
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(bytes(data))
    r = viewer.get(f"/addons/{APP}/versions/1.1.0")
    assert r.status_code == 409 and r.json()["error"]["message"] == "integrity failed"
    assert viewer.get(f"/addons/{APP}/versions/1.1.0/download").status_code == 409
    assert pg.ta_events(APP, ("integrity_failed",))
    assert viewer.get("/addons").json()["addons"][0]["integrity"] == "attention"
    alert = pg.conn.execute(
        "SELECT count(*) AS n FROM auth_events WHERE event = 'ta_integrity_failed'"
    )
    assert alert.fetchone()["n"] >= 1


def test_deprecate_undeprecate_replay_and_roles(admin, viewer, pg, three):
    path = f"/addons/{APP}/versions/1.1.0"
    assert viewer.post(f"{path}/deprecate", json={"reason": "bad"}).status_code == 403
    assert admin.post(f"{path}/deprecate", json={"reason": "x", "extra": 1}).status_code == 422
    assert admin.post(f"{path}/deprecate", json={"reason": ""}).status_code == 422
    r = admin.post(f"{path}/deprecate", json={"reason": "breaks dashboards"})
    assert r.json() == {"app": APP, "version": "1.1.0", "deprecated": True, "changed": True}
    assert admin.post(f"{path}/deprecate", json={"reason": "again"}).json()["changed"] is False
    v = viewer.get(f"/addons/{APP}/versions").json()["versions"][1]
    assert v["deprecated"]["reason"] == "breaks dashboards" and v["deprecated"]["by"] == "ops"
    assert viewer.get("/addons").json()["addons"][0]["deprecated_count"] == 1
    assert admin.post(f"{path}/undeprecate", json={"reason": "fixed"}).json()["deprecated"] is False
    assert len(pg.ta_versions(APP)) == 3  # nothing deleted or rewritten


def test_revert_lab_only_confirm_and_roll_forward(admin, viewer, pg, three, splunk):
    path = f"/addons/{APP}/versions"
    assert viewer.post(f"{path}/1.0.0/revert", json={"environment": "lab"}).status_code == 403
    r = admin.post(f"{path}/1.0.0/revert", json={"environment": "prod"})
    assert r.status_code == 409 and "Phase 18" in r.json()["error"]["message"]
    admin.post(f"{path}/1.0.0/deprecate", json={"reason": "old"})
    r = admin.post(f"{path}/1.0.0/revert", json={"environment": "lab", "confirm": "1.1.0"})
    assert r.status_code == 409 and r.json()["error"]["message"] == "type the version to confirm"
    r = admin.post(f"{path}/1.0.0/revert", json={"environment": "lab", "confirm": "1.0.0"})
    assert r.status_code == 200, r.text
    assert (r.json()["current_version"], r.json()["previous_version"]) == ("1.0.0", "1.2.0")
    r = admin.post(f"{path}/1.2.0/revert", json={"environment": "lab"})  # roll forward
    assert r.status_code == 200 and pg.ta(APP)["current_version"] == "1.2.0"
    assert [s for s, _ in splunk.updated] == [
        hashlib.sha256(three[v]).hexdigest() for v in ("1.0.0", "1.2.0")
    ]
    for v in three:  # every version stays downloadable
        assert viewer.get(f"{path}/{v}/download").content == three[v]
    assert {e["event"] for e in pg.ta_events(APP)} >= {"reverted", "deprecated"}


def test_revert_of_a_missing_package_is_refused(admin, pg, three, splunk, root):
    pg.conn.execute("SELECT 1")
    key = pg.artifact(APP, "1.0.0", "promoted")["sha256"]
    (root / f"{key}.tgz").rename(root / "moved")  # test-only: the store has no delete
    r = admin.post(f"/addons/{APP}/versions/1.0.0/revert", json={"environment": "lab"})
    assert r.status_code == 409 and r.json()["error"]["message"] == "package missing"
    assert splunk.updated == []


def test_migration_report_is_admin_only(admin, viewer, three):
    assert viewer.get("/addons/migration").status_code == 403
    assert admin.get("/addons/migration").json()["counts"]["stored"] == 3


# --- masked regression sets --------------------------------------------------------------------


def test_updates_use_the_masked_set_else_v1_samples_else_a_note(pg, tmp_path, root, three):
    from conftest import PROFILE
    from psycopg.types.json import Jsonb

    purged = str(root.parent / "uploads" / "gone.log")  # inside the runs folder, purged
    pg.conn.execute(
        "UPDATE jobs SET state = %s, sample_path = %s", (Jsonb({"profile": PROFILE}), purged)
    )
    reg = regression_tgz('{"user":"user1@example.com"}\n', OWNER, 1)
    pg.add_artifact(APP, "1.0.0", "regression", PackageStore(root).put(reg), len(reg))
    prod = update.load_production(pg, tmp_path / "runs", APP, root)
    assert [s.label for s in prod.old] == ["v1.0.0 masked regression set"]
    assert prod.old[0].text == '{"user":"user1@example.com"}\n'
    assert len(prod.notes) == 2 and all("no regression set" in n for n in prod.notes)
    assert prod.version == "1.2.0" and prod.profile is not None


def test_masked_regression_needs_a_clean_scan_and_passing_checks(tmp_path, monkeypatch):
    from conftest import FIXTURES, PROFILE, FakeSplunk

    from parsemaxxing import masking
    from parsemaxxing.agents.profiler import LogProfile
    from parsemaxxing.orchestrator import run as run_mod
    from parsemaxxing.validator.index_time import Check, Report

    r = run_mod.Run(
        FIXTURES / "acme_fw.log", None, FakeSplunk([]), "pmx_test", tmp_path, print, 3, None
    )
    r.caps = type("Caps", (), {"reserve": lambda self, n: None})()
    r.st, r.app = "acme:fw__test_x_1", "TA-x__test_x"
    r.splunk.wait_stable = lambda *a, **k: 1
    ok = Report([Check("c", True, "", "")])
    monkeypatch.setattr(run_mod.index_validator, "validate", lambda *a, **k: ok)
    monkeypatch.setattr(run_mod.Run, "cim_report", lambda self, *a, **k: ok)
    prof = LogProfile(**PROFILE)
    seen = {}
    monkeypatch.setattr(  # the masker's own rules are tested by its suite
        masking, "survivors", lambda o, m, allow: seen.update(allow=allow) or []
    )
    r.confs = {"index": {}, "extraction": {}, "cim": {"eventtypes": {"pmx_et_traffic": {}}}}
    info, tgz = r.masked_regression(prof)
    assert {"pmx_et_traffic", r.st, prof.sourcetype} <= seen["allow"]
    assert info["status"] == "ready" and hashlib.sha256(tgz).hexdigest() == info["sha256"]
    with tarfile.open(fileobj=io.BytesIO(tgz)) as tar:
        assert set(tar.getnames()) == {"masked.log", "manifest.json"}
    assert update.masked_samples(tgz)  # the update side reads it back
    monkeypatch.setattr(masking, "survivors", lambda o, m, a: ["line 1 col 1"])
    assert r.masked_regression(prof) == (
        {"status": "not_stored", "reason": "unmasked tokens"},
        None,
    )
    monkeypatch.setattr(masking, "secret_scan", lambda text: ["jwt"])
    assert r.masked_regression(prof) == ({"status": "not_stored", "reason": "secret scan"}, None)
    monkeypatch.undo()
    monkeypatch.setattr(run_mod.index_validator, "validate", lambda *a, **k: ok)
    monkeypatch.setattr(masking, "survivors", lambda o, m, a: [])
    bad = Report([Check("c", False, "", "")])
    monkeypatch.setattr(run_mod.Run, "cim_report", lambda self, *a, **k: bad)
    assert r.masked_regression(prof)[0] == {"status": "not_stored", "reason": "checks failed"}
    r.abort = lambda: "lease lost"
    with pytest.raises(run_mod.RunAborted):  # a lost lease is never swallowed
        r.masked_regression(prof)


# --- CLI through the API ----------------------------------------------------------------------


def token(pg, username: str, role: str) -> str:
    user = make_user(pg.conn, username, role)
    who = Principal(str(user["id"]), username, Role(role), "session", "full", "s")
    raw, _ = Auth(pg.conn, AuthSettings()).create_token(who, "cli", Role(role), 30, "t")
    return raw


@pytest.fixture
def run_cli(app, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("PARSEMAXXING_API_URL", raising=False)
    tc = TestClient(app, base_url=URL)

    def send(request, timeout):
        path = request.full_url.removeprefix(URL)
        r = tc.request(
            request.get_method(), path, headers=dict(request.header_items()), content=request.data
        )
        return r.status_code, r.content

    def go(*argv, raw):
        monkeypatch.setenv("PARSEMAXXING_API_TOKEN", raw)
        code = cli.main(["--env-file", str(tmp_path / "none.env"), *argv], api_send=send)
        out, err = capsys.readouterr()
        return code, out, err

    return go


def test_cli_versions_show_diff_download_rollback(pg, run_cli, three, tmp_path, splunk):
    raw = token(pg, "reader", "viewer")
    code, out, _ = run_cli("versions", APP, raw=raw)
    assert code == 0 and out.splitlines()[0].startswith("1.2.0") and "current" in out
    code, out, _ = run_cli("show", APP, "1.0.0", raw=raw)
    assert code == 0 and "default/props.conf" in out
    code, out, _ = run_cli("show", APP, "1.0.0", "default/props.conf", raw=raw)
    assert "[acme:fw]" in out
    code, out, _ = run_cli("diff", APP, "1.0.0", "1.2.0", raw=raw)
    assert code == 0 and "changed: default/props.conf" in out
    dest = tmp_path / "dl"
    code, out, err = run_cli("download", APP, "1.1.0", "--out", str(dest), raw=raw)
    assert code == 0, err
    assert (dest / f"{APP}-1.1.0.tgz").read_bytes() == three["1.1.0"]
    assert (dest / "SHA256SUMS").read_text().startswith(hashlib.sha256(three["1.1.0"]).hexdigest())
    code, _, err = run_cli("rollback", "lab", APP, "1.0.0", raw=raw)
    assert code == 4 and "HTTP 403" in err  # a viewer token cannot revert
    admin = token(pg, "opsadmin", "admin")
    code, out, err = run_cli("rollback", "prod", APP, "1.0.0", raw=admin)
    assert code == 4 and "Phase 18" in err
    code, out, err = run_cli("rollback", "lab", APP, "1.0.0", raw=admin)
    assert code == 0 and "rolled back to 1.0.0 (was 1.2.0)" in out, err


# --- appsec P17b fixes ------------------------------------------------------------------------


def test_an_unapproved_masked_set_is_never_stored(pg, tmp_path, root):
    jid = job(pg, "new00003")
    records = promote.PgRecords(pg.conn, tmp_path / "runs")
    promoted, tested = build(tmp_path, "1.0.0"), b"tested bytes"
    regression = regression_tgz("masked line\n", jid, 1)
    (records.dir(jid) / promote.REGRESSION_FILE).write_bytes(regression)
    ready = {"status": "ready", "sha256": hashlib.sha256(regression).hexdigest()}
    record = {
        "job": jid,
        "app": APP,
        "sourcetype": ST,
        "vendor": "acme",
        "product": "firewall",
        "approved_sha256": hashlib.sha256(tested).hexdigest(),
        "masked_regression": ready,
        "approved_masked_sha256": "f" * 64,  # a different set was approved
    }
    sha = hashlib.sha256(promoted).hexdigest()
    promote._register(records, record, "1.0.0", sha, {"promoted": promoted, "tested": tested})
    assert {a["kind"] for a in pg.artifacts(APP)} == {"promoted", "tested"}


@pytest.mark.parametrize(
    ("named", "kept", "why"),
    [
        ("c" * 64, True, "kept"),
        (None, False, "not kept: the approval did not name the masked set"),
        ("d" * 64, False, "not kept: the approval named another masked set"),
    ],
)
def test_approval_binds_only_the_masked_set_it_names(tmp_path, named, kept, why):
    import json

    runs = tmp_path / "runs"
    d = promote.runs_root(runs) / "job00002"
    d.mkdir(mode=0o700)
    body = {
        "status": "awaiting_approval",
        "sha256_test": "a" * 64,
        "masked_regression": {"status": "ready", "sha256": "c" * 64},
    }
    (d / "record.json").write_text(json.dumps(body))
    promote.approve(runs, "job00002", "a" * 64, by="ops", masked_sha256=named)
    record = promote.load(runs, "job00002")
    assert record["status"] == "approved"  # the approval stands either way
    assert record.get("approved_masked_sha256") == ("c" * 64 if kept else None)
    assert record["events"][-1]["masked_regression"] == why


def test_approve_route_and_cli_send_the_masked_hash(pg, app, run_cli, tmp_path):
    from psycopg.types.json import Jsonb

    jid = job(pg, "apr00001")
    record = {"sha256_test": "a" * 64, "masked_regression": {"status": "ready", "sha256": "c" * 64}}
    pg.conn.execute(
        "UPDATE jobs SET status = 'awaiting_approval', record = %s WHERE id = %s",
        (Jsonb(record), jid),
    )
    with api_client(app) as c:
        sign_in(c, pg.conn, "approver")
        bad = c.post(f"/runs/{jid}/approve", json={"sha256": "a" * 64, "masked_sha256": "zz"})
        assert bad.status_code == 422
    raw = token(pg, "cliapprover", "admin")
    code, _, err = run_cli(
        "approve", jid, "--sha256", "a" * 64, "--masked-sha256", "c" * 64, raw=raw
    )
    assert code == 0, err
    assert pg.get(jid)["record"]["approved_masked_sha256"] == "c" * 64


def test_a_tampered_existing_key_at_register_is_an_alert(pg, tmp_path, root):
    jid = job(pg, "new00004")
    records = promote.PgRecords(pg.conn, tmp_path / "runs")
    promoted, tested = build(tmp_path, "1.0.0"), b"tested bytes"
    key = PackageStore(root).put(promoted)
    path = root / f"{key}.tgz"
    path.chmod(0o644)
    path.write_bytes(promoted[:-1] + bytes([promoted[-1] ^ 1]))
    record = {"job": jid, "app": APP, "approved_sha256": hashlib.sha256(tested).hexdigest()}
    from parsemaxxing.ta_store import IntegrityError

    with pytest.raises(IntegrityError):
        promote._register(records, record, "1.0.0", key, {"promoted": promoted, "tested": tested})
    assert [e["event"] for e in pg.events(jid) if e["event"] == "integrity_failed"]
    row = pg.conn.execute(
        "SELECT actor FROM auth_events WHERE event = 'ta_integrity_failed'"
    ).fetchone()
    assert row["actor"] == "system" and pg.ta(APP) is None


def test_revert_of_a_tampered_package_and_unknown_targets_are_audited(admin, pg, three, root):
    r = admin.post(f"/addons/{APP}/versions/9.9.9/revert", json={"environment": "lab"})
    assert r.status_code == 404
    key = pg.artifact(APP, "1.0.0", "promoted")["sha256"]
    (root / f"{key}.tgz").chmod(0o644)
    (root / f"{key}.tgz").write_bytes(b"tampered")
    r = admin.post(f"/addons/{APP}/versions/1.0.0/revert", json={"environment": "lab"})
    assert r.status_code == 409 and r.json()["error"]["message"] == "integrity failed"
    rows = pg.conn.execute(
        "SELECT event, outcome, actor, detail FROM auth_events"
        " WHERE event IN ('ta_revert', 'ta_integrity_failed') ORDER BY id"
    ).fetchall()
    assert [(r["event"], r["detail"].get("reason")) for r in rows] == [
        ("ta_revert", "not found"),
        ("ta_integrity_failed", None),
        ("ta_revert", "integrity failed"),
    ]
    assert rows[1]["actor"] == "ops"


def test_run_package_from_the_store_is_audited(viewer, pg, three):
    pg.conn.execute(
        "UPDATE jobs SET status = 'done', record = %s WHERE id = %s",
        (psycopg.types.json.Jsonb({"app": APP}), OWNER),
    )
    r = viewer.get(f"/runs/{OWNER}/package")
    assert r.status_code == 200 and r.content == three["1.0.0"]
    assert [e["event"] for e in pg.ta_events(APP, ("downloaded",))] == ["downloaded"]
    n = pg.conn.execute("SELECT count(*) AS n FROM auth_events WHERE event = 'ta_download'")
    assert n.fetchone()["n"] == 1


def test_the_masked_set_is_shown_for_review(viewer, pg, tmp_path):
    from psycopg.types.json import Jsonb

    jid = job(pg, "rev00001")
    text = "".join(f"masked {i}\n" for i in range(250))
    reg = regression_tgz(text, jid, 250)
    d = promote.runs_root(tmp_path / "runs") / jid
    d.mkdir(mode=0o700)
    (d / promote.REGRESSION_FILE).write_bytes(reg)
    sha = hashlib.sha256(reg).hexdigest()
    pg.conn.execute(
        "UPDATE jobs SET record = %s WHERE id = %s",
        (Jsonb({"masked_regression": {"status": "ready", "sha256": sha}}), jid),
    )
    body = viewer.get(f"/runs/{jid}/masked-regression").json()
    assert body["status"] == "ready" and body["sha256"] == sha and body["line_count"] == 250
    assert len(body["lines"]) == 200 and body["approved"] is False
    (d / promote.REGRESSION_FILE).write_bytes(reg + b"x")
    assert viewer.get(f"/runs/{jid}/masked-regression").json()["reason"] == "changed after the run"
    pg.conn.execute(
        "UPDATE jobs SET record = %s WHERE id = %s",
        (Jsonb({"masked_regression": {"status": "not_stored", "reason": "secret scan"}}), jid),
    )
    assert viewer.get(f"/runs/{jid}/masked-regression").json() == {
        "status": "not_stored",
        "reason": "secret scan",
    }
    assert viewer.get("/runs/zzzz9999/masked-regression").status_code == 404


def test_one_addon_and_the_regression_reason(viewer, admin, pg, three):
    from psycopg.types.json import Jsonb

    (listed,) = viewer.get("/addons").json()["addons"]
    assert viewer.get(f"/addons/{APP}").json() == listed
    assert viewer.get("/addons/TA-parsemaxxing-acme-nothing").status_code == 404
    assert viewer.get("/addons/Splunk_SA_CIM").status_code == 422
    assert admin.get("/addons/migration").status_code == 200  # not taken by /addons/{app}
    not_stored = {"status": "not_stored", "reason": "unmasked tokens"}
    pg.conn.execute(
        "UPDATE jobs SET record = %s WHERE id = 'upd00001'",
        (Jsonb({"masked_regression": not_stored}),),
    )
    rows = {v["version"]: v for v in viewer.get(f"/addons/{APP}/versions").json()["versions"]}
    assert (rows["1.1.0"]["regression"], rows["1.1.0"]["regression_reason"]) == (
        "not_stored",
        "unmasked tokens",
    )
    assert rows["1.0.0"]["regression_reason"] is None
    assert viewer.get(f"/addons/{APP}/versions/1.1.0").json()["regression_reason"] == (
        "unmasked tokens"
    )


def test_package_words_hold_names_never_values(tmp_path):
    from conftest import FIXTURES, PROFILE, FakeSplunk

    from parsemaxxing.agents.profiler import LogProfile
    from parsemaxxing.orchestrator import run as run_mod

    r = run_mod.Run(
        FIXTURES / "acme_fw.log", None, FakeSplunk([]), "pmx_test", tmp_path, print, 3, None
    )
    r.st, r.app = "acme:fw__test_x_1", "TA-x__test_x"
    r.confs = {
        "index": {"TIME_PREFIX": "ts="},
        "extraction": {"props": {"EXTRACT-user": "user=(?<user>alice)"}},
        "cim": {"eventtypes": {"pmx_et_login": {"search": "user=alice"}}},
    }
    words = r.package_words(LogProfile(**PROFILE))
    assert {"TIME_PREFIX", "EXTRACT-user", "pmx_et_login", r.st, r.app} <= words
    assert not any("alice" in w or w == "ts=" for w in words)


def test_an_unreadable_existing_key_at_register_is_an_alert(pg, tmp_path, root):
    jid = job(pg, "new00005")
    records = promote.PgRecords(pg.conn, tmp_path / "runs")
    promoted, tested = build(tmp_path, "1.0.0"), b"tested bytes"
    key = hashlib.sha256(promoted).hexdigest()
    PackageStore(root)
    (root / f"{key}.tgz").symlink_to(tmp_path / "elsewhere")  # a link where the copy should be
    record = {"job": jid, "app": APP, "approved_sha256": hashlib.sha256(tested).hexdigest()}
    with pytest.raises(OSError):
        promote._register(records, record, "1.0.0", key, {"promoted": promoted, "tested": tested})
    n = pg.conn.execute("SELECT count(*) AS n FROM auth_events WHERE event = 'ta_integrity_failed'")
    assert n.fetchone()["n"] == 1 and pg.ta(APP) is None


def test_a_test_package_download_is_audited(viewer, pg, tmp_path):
    from psycopg.types.json import Jsonb

    jid = job(pg, "tst00001")
    d = promote.runs_root(tmp_path / "runs") / jid
    d.mkdir(mode=0o700)
    (d / "test.tgz").write_bytes(b"test package")
    pg.conn.execute(
        "UPDATE jobs SET status = 'awaiting_approval', record = %s WHERE id = %s",
        (Jsonb({"test_app": "TA-x__test_tst00001", "sha256_test": "a" * 64}), jid),
    )
    assert viewer.get(f"/runs/{jid}/package").content == b"test package"
    row = pg.conn.execute(
        "SELECT actor, detail FROM auth_events WHERE event = 'ta_download'"
    ).fetchone()
    assert row["actor"] == "watcher" and row["detail"]["kind"] == "test"
    assert row["detail"]["job"] == jid


@pytest.mark.parametrize(
    "url",
    [
        f"/addons/{APP}/versions/1.0.0/files/default/props.conf%0a",
        f"/addons/{APP}/versions/1.0.0/files/default/props.conf%0d%0a",
        f"/addons/{APP}%0a/versions/1.0.0",
        f"/addons/{APP}/versions/1.0.0%0a",
        f"/addons/{APP}/compare?from=1.0.0%0a&to=1.2.0",
        f"/addons/{APP}/compare?from=1.0.0&to=1.2.0&file=default/props.conf%0a",
    ],
)
def test_a_trailing_newline_is_refused(viewer, three, url):
    assert viewer.get(url).status_code in (404, 422), url
