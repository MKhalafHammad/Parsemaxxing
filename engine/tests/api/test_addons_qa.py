# ruff: noqa: F811 - pytest fixtures imported from test_addons_api are parameters here
"""QA suite for add-on version control (Phase 17b, design 7.15) over real PostgreSQL. Extends
test_addons_api.py (whose fixtures it reuses): integrity on every read path and on revert, API
traversal variants, compare across a revert, revert then roll forward byte-identical, deprecated
confirm, the Phase 18 refusal, an explicit role matrix (sessions and API tokens), download
audit, the v1 store migration edge cases, masked regression sets with real masking, an update
re-testing against the stored masked set, and the CLI download check. Splunk is faked.
"""

import hashlib
import os
import sys
from pathlib import Path

import pytest
from conftest import FIXTURES, api_client
from psycopg.types.json import Jsonb
from test_addons_api import (  # noqa: F401 - fixtures
    APP,
    OWNER,
    ST,
    admin,
    app,
    build,
    job,
    root,
    run_cli,
    splunk,
    three,
    token,
    viewer,
)

from parsemaxxing.orchestrator import promote, store_migration
from parsemaxxing.ta_store import PackageStore

V = f"/addons/{APP}/versions"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def tamper(pg, root, version: str, kind: str = "promoted") -> None:
    path = root / f"{pg.artifact(APP, version, kind)['sha256']}.tgz"
    path.chmod(0o644)
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0x10
    path.write_bytes(bytes(data))


def audit_rows(pg, event: str) -> list[dict]:
    return pg.conn.execute(
        "SELECT actor, outcome, detail FROM auth_events WHERE event = %s ORDER BY id", (event,)
    ).fetchall()


def snapshot(pg) -> tuple:
    versions = [{k: v for k, v in r.items() if k != "profile"} for r in pg.ta_versions(APP)]
    return versions, pg.artifacts(APP)


# --- integrity ---------------------------------------------------------------------------------


def test_tampered_target_refuses_revert_and_every_read(admin, viewer, pg, three, splunk, root):
    tamper(pg, root, "1.0.0")
    before = snapshot(pg)
    r = admin.post(f"{V}/1.0.0/revert", json={"environment": "lab"})
    assert r.status_code == 409 and r.json()["error"]["message"] == "integrity failed"
    assert splunk.updated == [] and pg.ta(APP)["current_version"] == "1.2.0"
    for path in (
        f"{V}/1.0.0",
        f"{V}/1.0.0/download",
        f"{V}/1.0.0/files/default/props.conf",
        f"/addons/{APP}/compare?from=1.0.0&to=1.2.0",
        f"/addons/{APP}/compare?from=1.2.0&to=1.0.0",
    ):
        r = viewer.get(path)
        assert r.status_code == 409 and r.json()["error"]["message"] == "integrity failed", path
    ev = pg.ta_events(APP, ("integrity_failed",))
    assert ev and all(e["data"]["version"] == "1.0.0" for e in ev)
    assert ev[0]["data"]["sha256"] == pg.artifact(APP, "1.0.0", "promoted")["sha256"]
    refused = [r for r in audit_rows(pg, "ta_revert") if r["outcome"] == "failure"]
    assert refused[-1]["detail"]["reason"] == "integrity failed"
    assert audit_rows(pg, "ta_integrity_failed")
    assert not pg.ta_events(APP, ("downloaded",))  # a refused download is not a download
    assert snapshot(pg) == before  # nothing rewritten, nothing removed
    # the other versions are unaffected
    assert viewer.get(f"{V}/1.1.0/download").content == three["1.1.0"]
    states = {v["version"]: v["integrity"] for v in viewer.get(V).json()["versions"]}
    assert states["1.0.0"] == "failed" and states["1.1.0"] != "failed"


def test_tampered_tested_package_only_fails_its_own_download(viewer, pg, three, root):
    tamper(pg, root, "1.1.0", "tested")
    assert viewer.get(f"{V}/1.1.0/download?package=tested").status_code == 409
    assert viewer.get(f"{V}/1.1.0/download").content == three["1.1.0"]
    (e,) = pg.ta_events(APP, ("integrity_failed",))
    assert e["data"]["kind"] == "tested"


def test_symlink_in_place_of_a_stored_package_is_integrity_failed(
    viewer, pg, three, root, tmp_path
):
    key = pg.artifact(APP, "1.1.0", "promoted")["sha256"]
    path = root / f"{key}.tgz"
    copy = tmp_path / "same-bytes.tgz"
    copy.write_bytes(path.read_bytes())  # even the right bytes are refused through a link
    path.chmod(0o644)
    path.rename(tmp_path / "moved-away")  # test-only: the store has no delete
    path.symlink_to(copy)
    r = viewer.get(f"{V}/1.1.0/download")
    assert r.status_code == 409 and r.json()["error"]["message"] == "integrity failed"


# --- file viewer through the API ---------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "%2e%2e/%2e%2e/etc/passwd",
        "%2e%2e%2fdefault%2fprops.conf",
        "..%2f..%2fdefault%2fprops.conf",
        "%252e%252e%252fdefault%252fprops.conf",
        "%2fdefault%2fprops.conf",
        "default%2f..%2fdefault%2fprops.conf",
        "default/.%2fprops.conf",
        "..%5cdefault%5cprops.conf",
        "default%5cprops.conf",
        "%c0%ae%c0%ae/default/props.conf",
        "default%ef%bc%8fprops.conf",
        "default/props.conf%00",
        "default/props.conf/",
        "default/props.conf%20",
        "DEFAULT/props.conf",
        f"{APP}%2fdefault%2fprops.conf",
        "TA-parsemaxxing-globex-firewall/default/props.conf",
        "local/props.conf",
        "metadata/local.meta",
        "default",
        "default/",
    ],
)
def test_api_file_viewer_refuses_encoded_traversal(viewer, three, path):
    r = viewer.get(f"{V}/1.0.0/files/{path}")
    assert r.status_code == 404, (path, r.status_code)
    assert "SHOULD_LINEMERGE" not in r.text


def test_api_file_viewer_bounds_path_version_and_app(viewer, three):
    assert viewer.get(f"{V}/1.0.0/files/{'a' * 201}").status_code == 422
    for bad in ("..%2f1.0.0", "1.0.0%2f..", "1.0", "01.0.0.0", "1.0.0-rc1"):
        r = viewer.get(f"{V}/{bad}/files/default/props.conf")
        assert r.status_code in (404, 422), bad
        assert "SHOULD_LINEMERGE" not in r.text
    for bad in (f"{APP}%2f..", "TA-parsemaxxing-acme-firewall..", "..%2fTA-parsemaxxing-x"):
        r = viewer.get(f"/addons/{bad}/versions/1.0.0/files/default/props.conf")
        assert r.status_code in (404, 422), bad


def test_api_file_viewer_serves_each_version_its_own_bytes(viewer, three):
    a = viewer.get(f"{V}/1.0.0/files/default/props.conf").json()
    b = viewer.get(f"{V}/1.2.0/files/default/props.conf").json()
    assert "FIELDALIAS-src" not in a["text"] and "s2 AS src" in b["text"]
    assert a["sha256"] == sha(a["text"].encode())


# --- compare ------------------------------------------------------------------------------------

SWAP = {"added": "removed", "removed": "added", "add": "remove", "remove": "add"}


def _mirror(fwd: dict, rev: dict) -> None:
    assert [(f["path"], SWAP.get(f["status"], f["status"])) for f in fwd["files"]] == [
        (f["path"], f["status"]) for f in rev["files"]
    ]
    for path, rows in fwd["confs"].items():
        flipped = sorted(
            (r["stanza"], r["key"] or "", SWAP.get(r["status"], r["status"]), r["to"], r["from"])
            for r in rows
        )
        back = sorted(
            (r["stanza"], r["key"] or "", r["status"], r["from"], r["to"])
            for r in rev["confs"][path]
        )
        assert flipped == back, path


def test_compare_non_adjacent_reversed_and_across_a_revert(admin, viewer, three, splunk):
    c = f"/addons/{APP}/compare"
    fwd = viewer.get(f"{c}?from=1.0.0&to=1.2.0").json()
    rev = viewer.get(f"{c}?from=1.2.0&to=1.0.0").json()
    _mirror(fwd, rev)
    props = {(r["key"], r["status"], r["to"]) for r in fwd["confs"]["default/props.conf"]}
    assert ("FIELDALIAS-src", "added", "s2 AS src") in props  # 1.1.0's s1 never shows
    assert not any(r["to"] == "s1 AS src" for r in fwd["confs"]["default/props.conf"])
    assert {(r["from"], r["to"]) for r in fwd["confs"]["default/app.conf"]} >= {("1.0.0", "1.2.0")}
    same = viewer.get(f"{c}?from=1.1.0&to=1.1.0").json()
    assert {f["status"] for f in same["files"]} == {"same"} and same["confs"] == {}
    assert admin.post(f"{V}/1.0.0/revert", json={"environment": "lab"}).status_code == 200
    # compare names versions, not "current": a revert changes nothing it reports
    assert viewer.get(f"{c}?from=1.0.0&to=1.2.0").json() == fwd
    assert viewer.get(f"{c}?from=1.2.0&to=1.0.0").json() == rev
    assert admin.post(f"{V}/1.2.0/revert", json={"environment": "lab"}).status_code == 200
    assert viewer.get(f"{c}?from=1.0.0&to=1.2.0").json() == fwd


def test_compare_unknown_versions_and_bad_params(viewer, three):
    c = f"/addons/{APP}/compare"
    assert viewer.get(f"{c}?from=1.0.0&to=9.9.9").status_code == 404
    assert viewer.get(f"{c}?from=../1.0.0&to=1.2.0").status_code == 422
    assert viewer.get(f"{c}?from=1.0.0").status_code == 422
    r = viewer.get(f"{c}?from=1.0.0&to=1.2.0&file=../../default/props.conf")
    assert r.status_code == 404


# --- revert and roll forward ---------------------------------------------------------------------


def test_revert_then_roll_forward_keeps_every_version_byte_identical(
    admin, viewer, pg, three, splunk
):
    before = snapshot(pg)
    sums_before = {v: viewer.get(f"{V}/{v}/sha256sums").text for v in three}
    assert admin.post(f"{V}/1.0.0/revert", json={"environment": "lab"}).status_code == 200
    assert pg.ta(APP)["current_version"] == "1.0.0"
    assert admin.post(f"{V}/1.1.0/revert", json={"environment": "lab"}).status_code == 200
    assert admin.post(f"{V}/1.2.0/revert", json={"environment": "lab"}).status_code == 200
    assert pg.ta(APP)["current_version"] == "1.2.0"
    assert snapshot(pg) == before  # versions and artifacts untouched by three reverts
    listed = [v["version"] for v in viewer.get(V).json()["versions"]]
    assert listed == ["1.2.0", "1.1.0", "1.0.0"]
    for v, data in three.items():
        r = viewer.get(f"{V}/{v}/download")
        assert r.status_code == 200 and r.content == data
        assert r.headers["x-parsemaxxing-sha256"] == sha(r.content)
        assert sha(r.content) == pg.artifact(APP, v, "promoted")["sha256"]
        assert sha(r.content) == next(x["sha256"] for x in pg.ta_versions(APP) if x["version"] == v)
        t = viewer.get(f"{V}/{v}/download?package=tested")
        assert t.content == f"tested {v}".encode()
        assert viewer.get(f"{V}/{v}/sha256sums").text == sums_before[v]
    assert [s for s, _ in splunk.updated] == [sha(three[v]) for v in ("1.0.0", "1.1.0", "1.2.0")]
    moves = [(e["data"].get("from"), e["data"].get("to")) for e in pg.ta_events(APP, ("reverted",))]
    assert sorted(moves) == sorted([("1.2.0", "1.0.0"), ("1.0.0", "1.1.0"), ("1.1.0", "1.2.0")])


def test_revert_to_the_current_version_is_a_no_op(admin, pg, three, splunk):
    r = admin.post(f"{V}/1.2.0/revert", json={"environment": "lab"})
    assert r.status_code == 200 and "nothing to do" in r.json()["result"]
    assert splunk.updated == [] and not pg.ta_events(APP, ("reverted",))


def test_deprecated_target_needs_confirm_everywhere(admin, pg, three, splunk):
    assert admin.post(f"{V}/1.1.0/deprecate", json={"reason": "bad"}).status_code == 200
    for body in (
        {"environment": "lab"},
        {"environment": "lab", "confirm": None},
        {"environment": "lab", "confirm": ""},
        {"environment": "lab", "confirm": "1.1.0 "},
        {"environment": "lab", "confirm": "1.1"},
        {"environment": "lab", "confirm": "yes"},
    ):
        r = admin.post(f"{V}/1.1.0/revert", json=body)
        assert (
            r.status_code == 409 and r.json()["error"]["message"] == "type the version to confirm"
        )
    # the v1 alias has no confirm field: a deprecated target is refused there
    r = admin.post(f"/tas/{APP}/rollback", json={"version": "1.1.0"})
    assert r.status_code == 409
    assert splunk.updated == [] and pg.ta(APP)["current_version"] == "1.2.0"
    ok = admin.post(f"{V}/1.1.0/revert", json={"environment": "lab", "confirm": "1.1.0"})
    assert ok.status_code == 200 and pg.ta(APP)["current_version"] == "1.1.0"
    # a version that is not deprecated needs no confirm
    assert admin.post(f"{V}/1.0.0/revert", json={"environment": "lab"}).status_code == 200


@pytest.mark.parametrize("env", ["prod", "acme-prod", "lab2", "lab_", "sandbox", "globex"])
def test_non_lab_environment_is_the_phase_18_refusal(admin, pg, three, splunk, env):
    r = admin.post(f"{V}/1.0.0/revert", json={"environment": env})
    assert r.status_code == 409 and "Phase 18" in r.json()["error"]["message"]
    assert splunk.updated == [] and pg.ta(APP)["current_version"] == "1.2.0"
    (row,) = audit_rows(pg, "ta_revert")
    assert row["outcome"] == "failure" and row["detail"]["reason"] == "environment"
    assert row["detail"]["environment"] == env


@pytest.mark.parametrize("env", ["LAB", "../lab", "lab\n", "", "-lab", "a" * 64])
def test_malformed_environment_is_422(admin, three, splunk, env):
    assert admin.post(f"{V}/1.0.0/revert", json={"environment": env}).status_code == 422
    assert splunk.updated == []


def test_revert_body_is_strict(admin, three, splunk):
    for body in (
        {},
        {"environment": "lab", "force": True},
        {"environment": "lab", "confirm": "x" * 21},
    ):
        assert admin.post(f"{V}/1.0.0/revert", json=body).status_code == 422
    assert splunk.updated == []


# --- role matrix -------------------------------------------------------------------------------

READS = [
    ("GET", "/addons"),
    ("GET", V),
    ("GET", f"{V}/1.0.0"),
    ("GET", f"{V}/1.0.0/files/default/props.conf"),
    ("GET", f"/addons/{APP}/compare?from=1.0.0&to=1.2.0"),
    ("GET", f"{V}/1.0.0/download"),
    ("GET", f"{V}/1.0.0/download?package=tested"),
    ("GET", f"{V}/1.0.0/sha256sums"),
]
SESSION_WRITES = [
    ("POST", f"{V}/1.1.0/deprecate", {"reason": "matrix"}),
    ("POST", f"{V}/1.1.0/undeprecate", {"reason": "matrix"}),
    ("GET", "/addons/migration", None),
]
REVERTS = [
    ("POST", f"{V}/1.0.0/revert", {"environment": "lab"}),
    ("POST", f"/tas/{APP}/rollback", {"version": "1.1.0"}),
]


def _as(app_, pg, who: str):
    c = api_client(app_)
    if who.endswith("token"):
        role = who.split("-")[0]
        c.headers["Authorization"] = f"Bearer {token(pg, f'mx-{who}', role)}"
    elif who != "anonymous":
        from conftest import sign_in

        sign_in(c, pg.conn, f"mx-{who}", who.split("-")[0])
    return c


@pytest.mark.parametrize("who", ["anonymous", "viewer-session", "viewer-token"])
def test_matrix_viewer_reads_never_writes(app, pg, three, splunk, who):
    with _as(app, pg, who) as c:
        for method, path in READS:
            status = c.request(method, path).status_code
            assert status == (401 if who == "anonymous" else 200), (who, path, status)
        for method, path, body in SESSION_WRITES + REVERTS:
            status = c.request(method, path, json=body).status_code
            assert status == (401 if who == "anonymous" else 403), (who, path, status)
    assert splunk.updated == [] and pg.ta(APP)["current_version"] == "1.2.0"
    assert pg.deprecations(APP) == {}


def test_matrix_admin_session_does_everything(app, pg, three, splunk):
    with _as(app, pg, "admin-session") as c:
        for method, path in READS:
            assert c.request(method, path).status_code == 200, path
        for method, path, body in SESSION_WRITES + REVERTS:
            assert c.request(method, path, json=body).status_code == 200, path


def test_matrix_admin_token_reverts_but_never_deprecates_or_reads_migration(app, pg, three, splunk):
    """Deprecation and the migration report need an interactive admin session (AdminSession);
    revert accepts an admin API token so `parsemaxxing rollback` works."""
    with _as(app, pg, "admin-token") as c:
        for method, path in READS:
            assert c.request(method, path).status_code == 200, path
        for method, path, body in SESSION_WRITES:
            assert c.request(method, path, json=body).status_code == 403, path
        for method, path, body in REVERTS:
            assert c.request(method, path, json=body).status_code == 200, path
    assert pg.deprecations(APP) == {}


def test_viewer_responses_carry_no_secret_values(viewer, three):
    for method, path in READS:
        body = viewer.request(method, path).text.lower()
        for word in ("deploy-token", "search-token", "test-key", "password", "kek"):
            assert word not in body, (path, word)


def test_idor_unknown_app_or_version_is_404_on_every_route(admin, viewer, three, splunk):
    other = "TA-parsemaxxing-globex-firewall"
    for c, method, path, body in (
        (viewer, "GET", f"/addons/{other}/versions", None),
        (viewer, "GET", f"/addons/{other}/versions/1.0.0", None),
        (viewer, "GET", f"/addons/{other}/versions/1.0.0/files/default/props.conf", None),
        (viewer, "GET", f"/addons/{other}/versions/1.0.0/download", None),
        (viewer, "GET", f"/addons/{other}/versions/1.0.0/sha256sums", None),
        (viewer, "GET", f"/addons/{other}/compare?from=1.0.0&to=1.2.0", None),
        (viewer, "GET", f"{V}/7.0.0/download", None),
        (viewer, "GET", f"{V}/7.0.0/sha256sums", None),
        (viewer, "GET", f"/addons/{APP}/compare?from=7.0.0&to=1.2.0", None),
        (admin, "POST", f"/addons/{other}/versions/1.0.0/deprecate", {"reason": "x"}),
        (admin, "POST", f"{V}/7.0.0/deprecate", {"reason": "x"}),
        (admin, "POST", f"{V}/7.0.0/undeprecate", {"reason": "x"}),
        (admin, "POST", f"/addons/{other}/versions/1.0.0/revert", {"environment": "lab"}),
        (admin, "POST", f"{V}/7.0.0/revert", {"environment": "lab"}),
    ):
        assert c.request(method, path, json=body).status_code == 404, path
    assert splunk.updated == []


# --- download audit ----------------------------------------------------------------------------


def test_every_download_is_audited_with_who_what_and_hash(viewer, pg, three):
    for v, kind in (("1.0.0", "promoted"), ("1.2.0", "tested"), ("1.0.0", "promoted")):
        assert viewer.get(f"{V}/{v}/download?package={kind}").status_code == 200
    events = [e["data"] for e in pg.ta_events(APP, ("downloaded",))]
    assert len(events) == 3 and {e["by"] for e in events} == {"watcher"}
    for e in events:
        assert e["sha256"] == pg.artifact(APP, e["version"], e["kind"])["sha256"]
    rows = audit_rows(pg, "ta_download")
    assert len(rows) == 3 and {r["actor"] for r in rows} == {"watcher"}
    assert sorted((r["detail"]["version"], r["detail"]["kind"]) for r in rows) == [
        ("1.0.0", "promoted"),
        ("1.0.0", "promoted"),
        ("1.2.0", "tested"),
    ]
    # viewing, comparing and sums are reads, not downloads
    viewer.get(f"{V}/1.0.0")
    viewer.get(f"{V}/1.0.0/sha256sums")
    viewer.get(f"/addons/{APP}/compare?from=1.0.0&to=1.2.0")
    assert len(audit_rows(pg, "ta_download")) == 3


def test_failed_and_refused_downloads_are_not_counted(viewer, pg, three):
    assert viewer.get(f"{V}/9.9.9/download").status_code == 404
    assert viewer.get(f"{V}/1.0.0/download?package=regression").status_code == 422
    assert viewer.get(f"{V}/1.0.0/download?package=../promoted").status_code == 422
    assert not pg.ta_events(APP, ("downloaded",)) and not audit_rows(pg, "ta_download")


# --- the v1 store migration --------------------------------------------------------------------


def test_v1_migration_links_wrong_tested_hash_and_recovery(pg, tmp_path, root, admin):
    runs = tmp_path / "runs"
    a, b, c = build(tmp_path, "1.0.0"), build(tmp_path, "1.1.0", "x"), build(tmp_path, "1.2.0", "y")
    tested = b"v1 tested bytes"
    j1 = job(pg, "v1qa0001", {"sha256_test": sha(tested)})
    j2, j3 = job(pg, "v1qa0002"), job(pg, "v1qa0003")
    rec = {"app": APP, "sourcetype": ST, "vendor": "acme", "product": "firewall", "job": j1}
    pg.register_ta(rec, "1.0.0", sha(a))
    pg.add_version(APP, "1.0.0", "1.1.0", j2, sha(b))
    pg.add_version(APP, "1.1.0", "1.2.0", j3, sha(c))
    folder = {j: promote.runs_root(runs) / j for j in (j1, j2, j3)}
    for d in folder.values():
        d.mkdir(mode=0o700, exist_ok=True)
    (folder[j1] / "promoted.tgz").write_bytes(a)
    (folder[j1] / "test.tgz").write_bytes(b"not the approved test package")
    outside = tmp_path / "outside.tgz"
    outside.write_bytes(b)  # the right bytes, but behind a link: never followed
    (folder[j2] / "promoted.tgz").symlink_to(outside)
    out = store_migration.migrate_store(pg.conn, runs, root)
    assert out["counts"] == {"stored": 1, "missing": 2, "mismatch": 0, "already": 0}
    assert {x["kind"] for x in pg.artifacts(APP, "1.0.0")} == {"promoted"}  # bad tested skipped
    tested_events = [
        e["data"] for e in pg.ta_events(APP, ("store_migration",)) if e["data"]["kind"] == "tested"
    ]
    assert tested_events == [{"version": "1.0.0", "kind": "tested", "result": "mismatch"}]
    assert outside.read_bytes() == b
    keys = set(PackageStore(root).keys())
    rep = admin.get("/addons/migration").json()
    assert {r["version"]: r["result"] for r in rep["versions"]} == {
        "1.0.0": "stored",
        "1.1.0": "missing",
        "1.2.0": "missing",
    }
    # the operator restores the files and reruns: recovered, nothing else changed
    (folder[j2] / "promoted.tgz").unlink()
    (folder[j2] / "promoted.tgz").write_bytes(b)
    (folder[j3] / "promoted.tgz").write_bytes(b"tampered v1 copy")
    again = store_migration.migrate_store(pg.conn, runs, root)
    assert again["counts"] == {"stored": 1, "missing": 0, "mismatch": 1, "already": 1}
    assert set(PackageStore(root).keys()) == keys | {sha(b)}
    third = store_migration.migrate_store(pg.conn, runs, root)
    assert third["counts"]["already"] == 2 and third["counts"]["stored"] == 0
    rep = store_migration.report(pg.conn)
    assert rep["counts"]["stored"] == 2 and rep["counts"]["mismatch"] == 1
    assert PackageStore(root).verify_all() == dict.fromkeys(PackageStore(root).keys(), "ok")


# --- masked regression sets with real masking --------------------------------------------------

PLANTED = {
    "password": "PmxQaPlantPw01",
    "token": "PmxQaPlantTok02",  # gitleaks:allow
    "aws": "AKIAPMXQAPLANT0EXAMP",
}


def _run(tmp_path, monkeypatch, text: str, passed: bool = True):
    from conftest import FakeSplunk

    from parsemaxxing.orchestrator import run as run_mod
    from parsemaxxing.validator.index_time import Check, Report

    sample = tmp_path / "sample.log"
    sample.write_text(text)
    r = run_mod.Run(sample, None, FakeSplunk([]), "pmx_test", tmp_path, print, 3, None)
    r.caps = type("Caps", (), {"reserve": lambda self, n: None})()
    r.st, r.app = "acme:fw__test_x_1", "TA-x__test_x"
    r.splunk.wait_stable = lambda *a, **k: 1
    rep = Report([Check("c", passed, "", "")])
    monkeypatch.setattr(run_mod.index_validator, "validate", lambda *a, **k: rep)
    monkeypatch.setattr(run_mod.Run, "cim_report", lambda self, *a, **k: rep)
    return r


def _prof():
    from conftest import PROFILE

    from parsemaxxing.agents.profiler import LogProfile

    return LogProfile(**PROFILE)


def test_stored_masked_set_holds_no_planted_secret_or_identifier(tmp_path, monkeypatch):
    from parsemaxxing.masking import secret_scan
    from parsemaxxing.orchestrator import update

    # acme_ssh: the fixture survivors() passes clean (see the masking suite for the others)
    lines = (FIXTURES / "acme_ssh.log").read_text().splitlines()[:20]
    lines += [
        f"Oct 20 08:09:00 bastion01 sshd[77]: password={PLANTED['password']} from 192.0.2.77",
        f'Oct 20 08:09:01 bastion01 sshd[78]: token="{PLANTED["token"]}" from 192.0.2.78',
        f"Oct 20 08:09:02 bastion01 sshd[79]: {PLANTED['aws']} from 192.0.2.79",
    ]
    r = _run(tmp_path, monkeypatch, "\n".join(lines) + "\n")
    info, tgz = r.masked_regression(_prof())
    assert info["status"] == "ready" and sha(tgz) == info["sha256"]
    text = update.masked_samples(tgz)
    for value in (*PLANTED.values(), "192.0.2.77", "bastion01"):
        assert value not in text
    assert secret_scan(text) == []


def test_masked_set_not_stored_when_checks_fail_with_real_masking(tmp_path, monkeypatch):
    lines = (FIXTURES / "acme_ssh.log").read_text().splitlines()[:5]
    r = _run(tmp_path, monkeypatch, "\n".join(lines) + "\n", passed=False)
    assert r.masked_regression(_prof()) == (
        {"status": "not_stored", "reason": "checks failed"},
        None,
    )


def test_masked_set_not_stored_when_a_secret_survives_masking(tmp_path, monkeypatch):
    """Whatever the masker misses, a secret_scan finding on the masked text keeps the set out."""
    import parsemaxxing.masking as masking

    lines = (FIXTURES / "acme_ssh.log").read_text().splitlines()[:5]
    monkeypatch.setattr(masking, "secret_scan", lambda text: ["slack_token"])
    r = _run(tmp_path, monkeypatch, "\n".join(lines) + "\n")
    assert r.masked_regression(_prof()) == ({"status": "not_stored", "reason": "secret scan"}, None)


# --- an update re-tests against the stored masked set -------------------------------------------


def test_update_retests_the_stored_masked_set(pg, tmp_path, root, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "orchestrator"))
    import test_update as tu

    from parsemaxxing.orchestrator import update
    from parsemaxxing.orchestrator.run import regression_tgz
    from parsemaxxing.ta_builder import package

    pkgs = tmp_path / "packages"
    pkgs.mkdir(mode=0o755)
    built = package.build_promoted(pkgs, APP, "1.0.0", tu.PROD_CONFS)
    data = built.path.read_bytes()
    built.path.unlink()
    jid = job(pg, OWNER)
    purged = str(promote.runs_root(tmp_path / "runs") / "uploads" / "gone.log")
    pg.conn.execute(
        "UPDATE jobs SET state = %s, sample_path = %s",
        (Jsonb({"profile": tu.FW_PROFILE}), purged),
    )
    rec = {"app": APP, "sourcetype": ST, "vendor": "acme", "product": "firewall", "job": jid}
    pg.register_ta(rec, "1.0.0", sha(data))
    store = PackageStore(root)
    pg.add_artifact(APP, "1.0.0", "promoted", store.put(data), len(data))
    masked = (
        "\n".join(
            f"ts={1792483219000 + i} action=accept proto=tcp src=198.18.0.{i} dst=198.19.0.{i}"
            f" dport=443 bytes={100 + i} rule=r1 dvc=host-1.example.com"
            for i in range(1, 6)
        )
        + "\n"
    )
    reg = regression_tgz(masked, OWNER, 5)
    pg.add_artifact(APP, "1.0.0", "regression", store.put(reg), len(reg))

    prod = update.load_production(pg, tmp_path / "runs", APP, root)
    label = "v1.0.0 masked regression set"
    assert [s.label for s in prod.old] == [label] and prod.notes == []
    labels = {"old": label, "new": tu.NEW}
    verdict = lambda **k: {labels[n]: tu.report(ok) for n, ok in k.items()}  # noqa: E731
    tu.scripted(
        monkeypatch,
        [verdict(old=True, new=False), verdict(old=False, new=True), verdict(old=True, new=True)],
        {
            "extraction": [verdict(old=True, new=True)],
            "cim": [verdict(old=True, new=True), verdict(old=True, new=True)],
        },
    )
    splunk = tu.UpdateSplunk()
    # production baselines are for sets without a manifest; the verdicts here are scripted
    monkeypatch.setattr(update.UpdateRun, "take_baselines", lambda self, st: None)
    replies = [
        tu.index_proposal() | {"time_format": "%Y-%m-%dT%H:%M:%S.%3NZ"},
        tu.index_proposal(),
    ]
    result, log, llm, _ = tu.go(tmp_path, pkgs, prod, splunk, replies)
    assert result.status == "passed", log
    # the masked set went to the sandbox as the old format, under its own source
    old_lines = [ln for st, lines in splunk.data.items() for _, ln in lines if "198.18.0.1 " in ln]
    assert old_lines and "parsemaxxing_old_1" in {src for *_, src in splunk.ingested}
    # and an attempt that broke it was rejected with the masked set named as the evidence
    second = llm._client.requests[1]["messages"][1]["content"]
    assert f"REGRESSION, this change breaks the old format ({label})" in second


# --- CLI download -------------------------------------------------------------------------------


def test_cli_download_refuses_a_changed_package_and_writes_nothing(
    pg, app, three, tmp_path, monkeypatch, capsys
):
    from fastapi.testclient import TestClient

    from parsemaxxing import cli

    url = "http://127.0.0.1:8080"
    tc = TestClient(app, base_url=url)

    def send(request, timeout):
        path = request.full_url.removeprefix(url)
        r = tc.request(
            request.get_method(), path, headers=dict(request.header_items()), content=request.data
        )
        body = r.content
        if "/download" in path:
            body = body[:-1] + bytes([body[-1] ^ 1])  # a proxy or disk flipped one byte
        return r.status_code, body

    monkeypatch.delenv("PARSEMAXXING_API_URL", raising=False)
    monkeypatch.setenv("PARSEMAXXING_API_TOKEN", token(pg, "dl-reader", "viewer"))
    dest = tmp_path / "dl"
    code = cli.main(
        ["--env-file", str(tmp_path / "none.env"), "download", APP, "1.0.0", "--out", str(dest)],
        api_send=send,
    )
    err = capsys.readouterr().err
    assert code != 0 and "does not match" in err
    assert not dest.exists() or list(dest.iterdir()) == []


def test_cli_download_tested_writes_package_and_sums(pg, run_cli, three, tmp_path):
    dest = tmp_path / "dl"
    code, out, err = run_cli(
        "download", APP, "1.2.0", "--tested", "--out", str(dest), raw=token(pg, "dl2", "viewer")
    )
    assert code == 0, err
    name = f"{APP}-1.2.0-tested.tgz"
    assert (dest / name).read_bytes() == b"tested 1.2.0"
    assert (dest / "SHA256SUMS").read_text() == f"{sha(b'tested 1.2.0')}  {name}\n"
    assert "(verified)" in out
    assert os.listdir(dest) == sorted([name, "SHA256SUMS"]) or set(os.listdir(dest)) == {
        name,
        "SHA256SUMS",
    }


def test_masked_set_not_stored_when_a_real_token_survives(tmp_path, monkeypatch):
    """appsec P17b-H1: a token masking does not know (here an employee code in free text) is
    reported by survivors(), and the set is not stored."""
    lines = (FIXTURES / "acme_ssh.log").read_text().splitlines()[:5]
    lines.append("Oct 20 08:09:03 bastion01 sshd[80]: note employee zqx7acmeemp opened a shell")
    r = _run(tmp_path, monkeypatch, "\n".join(lines) + "\n")
    assert r.masked_regression(_prof()) == (
        {"status": "not_stored", "reason": "unmasked tokens"},
        None,
    )


# --- appsec M1: every integrity failure writes the event and the audit row ---------------------


def _done(pg, jid: str = OWNER) -> None:
    pg.conn.execute(
        "UPDATE jobs SET status = 'done', record = %s WHERE id = %s",
        (Jsonb({"app": APP, "sourcetype": ST, "job": jid}), jid),
    )


def _integrity_audit(pg) -> list[dict]:
    return [r for r in audit_rows(pg, "ta_integrity_failed") if r["outcome"] == "failure"]


def test_m1_run_package_integrity_failure_is_event_and_audit(viewer, pg, three, root):
    _done(pg)
    tamper(pg, root, "1.0.0")
    r = viewer.get(f"/runs/{OWNER}/package")
    assert r.status_code == 409 and r.json()["error"]["message"] == "integrity failed"
    assert [e["data"]["version"] for e in pg.ta_events(APP, ("integrity_failed",))] == ["1.0.0"]
    (row,) = _integrity_audit(pg)
    assert row["actor"] == "watcher" and row["detail"]["version"] == "1.0.0"


def test_m1_update_worker_integrity_failure_is_event_and_audit(pg, tmp_path, three, root):
    from parsemaxxing.orchestrator import update

    tamper(pg, root, "1.2.0")  # the current version the update starts from
    with pytest.raises(promote.IntegrityFailed):
        update.load_production(pg, tmp_path / "runs", APP, root)
    assert pg.ta_events(APP, ("integrity_failed",))
    (row,) = _integrity_audit(pg)
    assert row["detail"]["version"] == "1.2.0" and row["detail"]["kind"] == "promoted"


def test_m1_revert_integrity_failure_is_event_and_audit(admin, pg, three, root, splunk):
    tamper(pg, root, "1.1.0")
    r = admin.post(f"{V}/1.1.0/revert", json={"environment": "lab"})
    assert r.status_code == 409 and splunk.updated == []
    assert [e["data"]["version"] for e in pg.ta_events(APP, ("integrity_failed",))] == ["1.1.0"]
    (row,) = _integrity_audit(pg)
    assert row["actor"] == "ops" and row["detail"]["version"] == "1.1.0"


def test_m1_promotion_onto_a_tampered_existing_key_is_event_and_audit(pg, tmp_path, root):
    from parsemaxxing.ta_store import IntegrityError

    jid = job(pg, "prm00001")
    records = promote.PgRecords(pg.conn, tmp_path / "runs")
    promoted, tested = build(tmp_path, "1.0.0"), b"approved test bytes"
    key = PackageStore(root).put(promoted)  # an earlier copy of the same bytes ...
    path = root / f"{key}.tgz"
    path.chmod(0o644)
    path.write_bytes(b"tampered in the store")  # ... changed on disk since
    record = {
        "job": jid,
        "app": APP,
        "sourcetype": ST,
        "vendor": "acme",
        "product": "firewall",
        "approved_sha256": sha(tested),
        "approved_by": "ops",
    }
    with pytest.raises(IntegrityError):
        promote._register(records, record, "1.0.0", key, {"promoted": promoted, "tested": tested})
    assert path.read_bytes() == b"tampered in the store"  # reported, never rewritten
    assert pg.ta(APP) is None and pg.artifacts(APP) == []
    (row,) = _integrity_audit(pg)
    assert row["actor"] == "system" and row["detail"]["sha256"] == key
    jobs_events = pg.conn.execute(
        "SELECT count(*) AS n FROM ledger WHERE job_id = %s AND event = 'integrity_failed'",
        (jid,),
    ).fetchone()["n"]
    assert jobs_events == 1


# --- appsec M2: the run package download of a done job is audited -------------------------------


def test_m2_run_package_download_is_audited(viewer, pg, three):
    _done(pg)
    r = viewer.get(f"/runs/{OWNER}/package")
    assert r.status_code == 200 and r.content == three["1.0.0"]
    (e,) = pg.ta_events(APP, ("downloaded",))
    assert e["data"]["version"] == "1.0.0" and e["data"]["by"] == "watcher"
    assert e["data"]["sha256"] == sha(three["1.0.0"])
    (row,) = audit_rows(pg, "ta_download")
    assert row["actor"] == "watcher" and row["outcome"] == "success"


# --- appsec L4: a revert refused with 404 is audited ---------------------------------------------


@pytest.mark.parametrize(
    "path",
    [f"{V}/7.0.0/revert", "/addons/TA-parsemaxxing-globex-firewall/versions/1.0.0/revert"],
)
def test_l4_revert_404_is_audited(admin, pg, three, splunk, path):
    r = admin.post(path, json={"environment": "lab"})
    assert r.status_code == 404 and splunk.updated == []
    (row,) = audit_rows(pg, "ta_revert")
    assert row["outcome"] == "failure" and row["actor"] == "ops"


def test_l4_v1_rollback_alias_404_is_audited(admin, pg, three, splunk):
    r = admin.post(f"/tas/{APP}/rollback", json={"version": "7.0.0"})
    assert r.status_code == 404
    (row,) = audit_rows(pg, "ta_rollback")
    assert row["outcome"] == "failure"


# --- appsec L5: compare past the caps says truncated ---------------------------------------------


def test_l5_compare_past_the_row_cap_is_truncated(viewer, three, monkeypatch):
    from parsemaxxing.ta_store import diff

    c = f"/addons/{APP}/compare?from=1.0.0&to=1.2.0"
    assert viewer.get(c).json()["truncated"] is False
    monkeypatch.setattr(diff, "MAX_ROWS", 1)
    body = viewer.get(c).json()
    assert body["truncated"] is True
    assert any(f.get("truncated") for f in body["files"])
    assert body["confs"]  # setting rows are still given


def test_l5_compare_past_the_line_cap_marks_the_file(monkeypatch):
    from parsemaxxing.ta_store import diff

    monkeypatch.setattr(diff, "MAX_LINES", 3)
    a = {"README": b"1\n2\n3\n4\n", "default/props.conf": b"[s]\nA = 1\n"}
    b = {"README": b"1\n2\n3\n5\n", "default/props.conf": b"[s]\nA = 2\n"}
    out = diff.compare(a, b)
    files = {f["path"]: f for f in out["files"]}
    assert out["truncated"] is True and files["README"].get("truncated") is True
    assert "README" not in out["text"] and "default/props.conf" in out["text"]


# --- appsec H1: the masked set a human saw is the one kept --------------------------------------


def _masked_run(pg, tmp_path, jid: str, text: str) -> bytes:
    from parsemaxxing.orchestrator.run import regression_tgz

    tgz = regression_tgz(text, jid, len(text.splitlines()))
    d = promote.runs_root(tmp_path / "runs") / jid
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    (d / promote.REGRESSION_FILE).write_bytes(tgz)
    job(pg, jid, {"masked_regression": {"status": "ready", "sha256": sha(tgz)}})
    return tgz


def test_h1_masked_regression_review_endpoint(viewer, pg, tmp_path, app):
    text = "".join(f"Oct 20 08:00:0{i} host-1 sshd[1]: Accepted for user{i}\n" for i in range(5))
    tgz = _masked_run(pg, tmp_path, "msk00001", text)
    r = viewer.get("/runs/msk00001/masked-regression").json()
    assert r["status"] == "ready" and r["sha256"] == sha(tgz) and r["line_count"] == 5
    assert r["lines"] == text.splitlines() and r["approved"] is False
    pg.conn.execute(
        "UPDATE jobs SET record = record || %s WHERE id = 'msk00001'",
        (Jsonb({"approved_masked_sha256": sha(tgz)}),),
    )
    assert viewer.get("/runs/msk00001/masked-regression").json()["approved"] is True
    path = promote.runs_root(tmp_path / "runs") / "msk00001" / promote.REGRESSION_FILE
    path.write_bytes(tgz + b"\0")
    changed = viewer.get("/runs/msk00001/masked-regression").json()
    assert changed == {"status": "not_stored", "reason": "changed after the run"}
    path.unlink()
    path.symlink_to(tmp_path / "elsewhere.tgz")
    assert viewer.get("/runs/msk00001/masked-regression").json()["reason"] == "removed"
    job(pg, "msk00002")
    assert viewer.get("/runs/msk00002/masked-regression").status_code == 404
    assert viewer.get("/runs/nosuch01/masked-regression").status_code == 404
    assert viewer.get("/runs/..%2f/masked-regression").status_code in (404, 422)


def test_h1_masked_regression_review_needs_a_viewer(app, pg, tmp_path):
    _masked_run(pg, tmp_path, "msk00003", "line one\n")
    with api_client(app) as c:
        assert c.get("/runs/msk00003/masked-regression").status_code == 401


@pytest.mark.parametrize(
    "approved",
    [None, "0" * 64, "changed"],
    ids=["never-approved", "other-hash", "file-changed"],
)
def test_h1_regression_kept_only_when_the_approved_sha_matches(pg, tmp_path, root, approved):
    jid = "kep" + {None: "00001", "0" * 64: "00002", "changed": "00003"}[approved]
    tgz = _masked_run(pg, tmp_path, jid, "masked line\n")
    records = promote.PgRecords(pg.conn, tmp_path / "runs")
    promoted, tested = build(tmp_path, "1.0.0"), b"tested bytes"
    record = {
        "job": jid,
        "app": APP,
        "sourcetype": ST,
        "vendor": "acme",
        "product": "firewall",
        "approved_sha256": sha(tested),
        "approved_by": "ops",
        "masked_regression": {"status": "ready", "sha256": sha(tgz)},
    }
    if approved == "changed":  # approved as seen, then the file changed before promotion
        record["approved_masked_sha256"] = sha(tgz)
        (records.dir(jid) / promote.REGRESSION_FILE).write_bytes(tgz + b"\0")
    elif approved is not None:
        record["approved_masked_sha256"] = approved
    promote._register(
        records, record, "1.0.0", sha(promoted), {"promoted": promoted, "tested": tested}
    )
    assert {a["kind"] for a in pg.artifacts(APP)} == {"promoted", "tested"}


def test_h1_regression_kept_when_the_approved_sha_matches(pg, tmp_path, root):
    tgz = _masked_run(pg, tmp_path, "kep00004", "masked line\n")
    records = promote.PgRecords(pg.conn, tmp_path / "runs")
    promoted, tested = build(tmp_path, "1.0.0"), b"tested bytes"
    record = {
        "job": "kep00004",
        "app": APP,
        "sourcetype": ST,
        "vendor": "acme",
        "product": "firewall",
        "approved_sha256": sha(tested),
        "approved_by": "ops",
        "masked_regression": {"status": "ready", "sha256": sha(tgz)},
        "approved_masked_sha256": sha(tgz),
    }
    promote._register(
        records, record, "1.0.0", sha(promoted), {"promoted": promoted, "tested": tested}
    )
    art = pg.artifact(APP, "1.0.0", "regression")
    assert art["sha256"] == sha(tgz) and PackageStore(root).get(art["sha256"]) == tgz


def test_h1_approval_pins_the_masked_set_shown(tmp_path):
    runs = tmp_path / "runs"
    d = promote.runs_root(runs) / "apr00001"
    d.mkdir(mode=0o700, parents=True)
    masked = {"status": "ready", "sha256": "b" * 64}
    rec = {"status": "awaiting_approval", "sha256_test": "a" * 64, "masked_regression": masked}
    (d / "record.json").write_text(__import__("json").dumps(rec))
    promote.approve(runs, "apr00001", "a" * 64, by="ops")  # did not name the set: nothing pinned
    assert "approved_masked_sha256" not in promote.load(runs, "apr00001")
    rec["status"] = "awaiting_approval"
    (d / "record.json").write_text(__import__("json").dumps(rec))
    promote.approve(runs, "apr00001", "a" * 64, by="ops", masked_sha256="b" * 64)
    assert promote.load(runs, "apr00001")["approved_masked_sha256"] == "b" * 64
    d2 = promote.runs_root(runs) / "apr00002"
    d2.mkdir(mode=0o700)
    (d2 / "record.json").write_text(
        '{"status": "awaiting_approval", "sha256_test": "%s", '
        '"masked_regression": {"status": "not_stored", "reason": "unmasked tokens"}}' % ("a" * 64)
    )
    promote.approve(runs, "apr00002", "a" * 64, by="ops")
    assert "approved_masked_sha256" not in promote.load(runs, "apr00002")
