"""Phase 15 app-shell API: settings (schema, write-only secrets, versions, history, export and
import with a reviewed diff), the LLM and Splunk connection tests, session expiry and "stay
signed in", admin MFA reset and unlock, the setup checklist, Security health, About, "Needs
you" and search. Adversarial: secret leak scan, LDAP bypass through the generic routes, replay,
unknown scopes, a changed diff, polling that must not extend a session."""

import dataclasses
import hashlib
import os
import uuid

import httpx
import openai
import pytest
from conftest import api_client, make_user, settings, sign_in

from parsemaxxing.api import app as api
from parsemaxxing.api import settings_api
from parsemaxxing.auth import events
from parsemaxxing.auth.service import Auth, _key
from parsemaxxing.secrets import Kek, Vault
from parsemaxxing.settings import PLATFORM, AuthSettings, Scope

SECRET = "sk-synthetic-llm-key-7c1e9a"  # noqa: S105  # gitleaks:allow
TOKEN = "synthetic-splunk-token-51d0"  # noqa: S105  # gitleaks:allow
GROUPS = ("llm", "splunk", "ui", "run", "auth", "ingest", "backup")


@pytest.fixture
def kek():
    return Kek(os.urandom(32))


@pytest.fixture
def app(pg, pg_dsn, tmp_path, kek):
    def clean():
        pg.conn.execute("DELETE FROM settings_groups WHERE grp = ANY(%s)", (list(GROUPS),))

    clean()
    s = dataclasses.replace(settings(tmp_path), runs_dir=tmp_path / "runs")
    app = api.create_app(s, dsn=pg_dsn, migrate=True, kek=kek)
    app.state.environ = {}  # no overrides unless a test sets them
    app.state.kek_path = tmp_path / "missing-kek"
    app.state.backups_dir = tmp_path / "no-backups"
    yield app
    clean()


@pytest.fixture
def admin(app, pg):
    with api_client(app) as c:
        c.user = sign_in(c, pg.conn, "root")
        yield c


@pytest.fixture
def viewer(app, pg):
    with api_client(app) as c:
        c.user = sign_in(c, pg.conn, "vera", "viewer")
        yield c


def put(c, group, values=None, version=None, **body):
    if version is None:
        version = c.get(f"/settings/{group}", params=_q(body)).json()["version"]
    return c.put(
        f"/settings/{group}",
        json={"values": values or {}, "expected_version": version, **body},
    )


def _q(body):
    return {k: body[k] for k in ("environment",) if k in body}


def configure_llm(c):
    r = put(c, "llm", {"base_url": "https://llm.example.com/v1", "model": "m1", "api_key": SECRET})
    assert r.status_code == 200, r.text
    return r


def configure_splunk(c):
    r = put(
        c,
        "splunk",
        {"host": "sandbox.example.com", "search_token": TOKEN, "deploy_token": TOKEN + "x"},
        environment="lab",
    )
    assert r.status_code == 200, r.text


# --- settings: schema and values -------------------------------------------------------------


def test_groups_list_schemas_with_secret_flags_and_the_ldap_route(viewer):
    groups = {g["group"]: g for g in viewer.get("/settings/groups").json()}
    llm = {f["name"]: f for f in groups["llm"]["fields"]}
    assert llm["api_key"]["secret"] and llm["api_key"]["default"] is None
    assert llm["base_url"]["env"] == "LLM_BASE_URL" and not llm["model"]["secret"]
    assert llm["run_token_ceiling"]["schema"]["maximum"] == 10_000_000
    assert groups["ldap"]["route"] == "/auth/ldap"
    assert {f["name"]: f for f in groups["splunk"]["fields"]}["host"]["scopes"] == ["environment"]


def test_secret_is_write_only_everywhere(admin, viewer, pg, kek):
    r = configure_llm(admin)
    field = r.json()["fields"]["api_key"]
    assert field["value"]["set"] is True and field["value"]["updated_at"]
    seen = [r.text]
    for c in (admin, viewer):
        seen.append(c.get("/settings/llm").text)
        seen.append(c.get("/settings/history", params={"group": "llm"}).text)
        seen.append(c.get("/settings/history", params={"all_scopes": True}).text)
        seen.append(c.get("/audit").text)
    seen.append(admin.get("/settings/export").text)
    assert not any(SECRET in s for s in seen)
    ref = pg.conn.execute(
        "SELECT value->>'api_key' AS ref FROM settings_groups WHERE grp = 'llm'"
    ).fetchone()["ref"]
    with Vault(pg.conn, kek).use(ref, PLATFORM) as p:
        assert p.text() == SECRET
    row = events.recent(pg.conn, event="settings_change")[0]
    assert row["detail"]["fields"] == ["api_key", "base_url", "model"]


def test_viewer_reads_values_with_sources(admin, viewer):
    configure_llm(admin)
    body = viewer.get("/settings/llm").json()
    assert body["fields"]["model"] == {
        "source": "platform",
        "read_only": False,
        "secret": False,
        "set_here": True,
        "settable_here": True,
        "value": "m1",
    }
    assert body["fields"]["run_token_ceiling"]["source"] == "default"


def test_stale_version_and_replay_are_refused(admin):
    v0 = admin.get("/settings/run").json()["version"]
    assert put(admin, "run", {"max_attempts": 3}, version=v0).status_code == 200
    replay = put(admin, "run", {"max_attempts": 4}, version=v0)
    assert replay.status_code == 409 and replay.json()["error"]["code"] == "conflict"
    assert admin.get("/settings/run").json()["fields"]["max_attempts"]["value"] == 3


def test_unset_resets_to_inherited(admin):
    put(admin, "run", {"max_attempts": 3})
    r = put(admin, "run", unset=["max_attempts"])
    assert r.json()["fields"]["max_attempts"] == r.json()["fields"]["max_attempts"] | {
        "value": 5,
        "source": "default",
    }


def test_environment_variable_makes_a_field_read_only(app, admin):
    app.state.environ = {"LLM_MODEL": "from-env", "LLM_API_KEY": "env-key-value"}
    body = admin.get("/settings/llm").json()["fields"]
    assert body["model"]["read_only"] and body["model"]["value"] == "from-env"
    assert body["api_key"]["value"]["set"] and not body["api_key"]["settable_here"]
    assert put(admin, "llm", {"model": "other"}).status_code == 422
    r = put(admin, "llm", {"api_key": "a-new-key-value"})
    assert r.status_code == 422 and "env-key-value" not in admin.get("/settings/llm").text


def test_refused_secret_write_leaves_no_vault_row(admin, pg):
    # search_token is per environment: refused at the platform, and the vault write rolls back
    r = put(admin, "splunk", {"search_token": TOKEN})
    assert r.status_code == 422 and TOKEN not in r.text
    assert pg.conn.execute("SELECT count(*) AS n FROM secrets").fetchone()["n"] == 0


@pytest.mark.parametrize(
    "values",
    [{"api_key": None}, {"api_key": "two\nlines"}, {"api_key": 12345}, {"api_key": ""}],
)
def test_bad_secret_values_are_refused_without_echo(admin, values):
    r = put(admin, "llm", values)
    assert r.status_code == 422 and "two\nlines" not in r.text


def test_unknown_scope_and_group_and_extra_fields(admin):
    assert admin.get("/settings/llm", params={"environment": "prod"}).status_code == 404
    assert admin.get("/settings/llm", params={"client": "acme"}).status_code == 404
    assert put(admin, "splunk", {"port": 8090}, version=0, environment="prod").status_code == 404
    assert admin.get("/settings/nope").status_code == 404
    assert admin.get("/settings/llm", params={"environment": "../x"}).status_code == 422
    r = admin.put("/settings/run", json={"values": {}, "expected_version": 0, "extra": 1})
    assert r.status_code == 422
    assert put(admin, "run", {"no_such_field": 1}).status_code == 422


def test_ldap_cannot_be_changed_through_the_generic_routes(admin):
    """The endpoint-change rules (bind password again, sessions ended) live on /auth/ldap."""
    assert admin.get("/settings/ldap").status_code == 404
    r = put(admin, "ldap", {"servers": [{"url": "ldaps://evil.example.com"}]}, version=0)
    assert r.status_code == 404
    doc = {
        "format": "parsemaxxing-settings/1",
        "scope": {"environment": "", "client": ""},
        "groups": {"ldap": {"version": 1, "values": {"servers": []}}},
    }
    assert admin.post("/settings/import/plan", json={"doc": doc}).status_code == 422


def test_splunk_settings_at_the_lab_environment(admin):
    configure_splunk(admin)
    body = admin.get("/settings/splunk", params={"environment": "lab"}).json()
    assert body["scope"]["level"] == "environment"
    assert body["fields"]["host"]["value"] == "sandbox.example.com"
    assert body["fields"]["search_token"]["value"]["set"]
    platform = admin.get("/settings/splunk").json()["fields"]
    assert not platform["host"]["settable_here"]


def test_history_pages_and_never_shows_secret_values(admin):
    configure_llm(admin)
    put(admin, "llm", {"model": "m2"})
    rows = admin.get("/settings/history", params={"group": "llm", "limit": 2}).json()
    assert len(rows) == 2 and rows[0]["new"] == "m2" and rows[1]["id"] < rows[0]["id"]
    older = admin.get("/settings/history", params={"group": "llm", "before": rows[-1]["id"]}).json()
    assert older and all(r["id"] < rows[-1]["id"] for r in older)
    key = next(r for r in older if r["field"] == "api_key")
    assert key["redacted"] and key["old"] is None and key["new"] is None
    assert admin.get("/settings/history", params={"limit": 201}).status_code == 422


def test_import_needs_the_reviewed_plan(admin):
    put(admin, "run", {"max_attempts": 3})
    put(admin, "ui", {"default_theme": "dark"})
    doc = admin.get("/settings/export").json()
    assert "ldap" not in doc["groups"] and doc["groups"]["run"]["values"] == {"max_attempts": 3}
    doc["groups"]["run"]["values"] = {"max_attempts": 7}
    plan = admin.post("/settings/import/plan", json={"doc": doc}).json()
    assert plan["changes"] == [{"group": "run", "field": "max_attempts", "old": 3, "new": 7}]
    assert admin.post("/settings/import/apply", json={"doc": doc}).status_code == 422
    stale = admin.post("/settings/import/apply", json={"doc": doc, "plan": "0" * 64})
    assert stale.status_code == 409
    r = admin.post("/settings/import/apply", json={"doc": doc, "plan": plan["plan"]})
    assert r.status_code == 200 and r.json()["applied"] == 1
    assert admin.get("/settings/run").json()["fields"]["max_attempts"]["value"] == 7
    again = admin.post("/settings/import/apply", json={"doc": doc, "plan": plan["plan"]})
    assert again.status_code == 409  # the reviewed diff no longer matches: nothing re-applied


def test_import_refuses_secrets(admin):
    doc = {
        "format": "parsemaxxing-settings/1",
        "scope": {"environment": "", "client": ""},
        "groups": {"llm": {"version": 1, "values": {"api_key": str(uuid.uuid4())}}},
    }
    assert admin.post("/settings/import/plan", json={"doc": doc}).status_code == 422


# --- connection tests ------------------------------------------------------------------------


def test_llm_test_needs_settings_and_respects_the_kill_switch(admin, pg):
    assert admin.post("/settings/llm/test").status_code == 409
    configure_llm(admin)
    pg.set_kill_switch(True)
    assert "kill switch" in admin.post("/settings/llm/test").json()["error"]["message"]


def test_llm_test_passes_and_a_change_reopens_the_checklist(admin, monkeypatch):
    calls = []

    def fake(base_url, model, key, timeout):
        calls.append((base_url, model, key, timeout))
        return {"tokens": 12}

    monkeypatch.setattr(settings_api, "llm_call", fake)
    configure_llm(admin)
    r = admin.post("/settings/llm/test")
    assert r.status_code == 200 and r.json()["ok"] and r.json()["tokens"] == 12
    assert calls == [("https://llm.example.com/v1", "m1", SECRET, settings_api.TEST_TIMEOUT_S)]
    assert SECRET not in r.text
    items = {i["id"]: i for i in admin.get("/setup/status").json()["items"]}
    assert items["llm_configured"]["done"] and items["llm_tested"]["done"]
    put(admin, "llm", {"api_key": "a-rotated-key-value"})  # same id, new vault version
    items = {i["id"]: i for i in admin.get("/setup/status").json()["items"]}
    assert not items["llm_tested"]["done"] and "changed" in items["llm_tested"]["reason"]


@pytest.mark.parametrize(
    ("kind", "reason"), [("connection", "unreachable"), ("timeout", "timeout"), ("other", "failed")]
)
def test_llm_test_failures_are_generic(admin, monkeypatch, pg, caplog, kind, reason):
    request = httpx.Request("POST", "https://llm.example.com/v1")
    error = {
        "connection": lambda: openai.APIConnectionError(request=request),
        "timeout": lambda: openai.APITimeoutError(request=request),
        "other": lambda: RuntimeError(f"boom {SECRET} at /srv/secret/path"),
    }[kind]()

    def fail(*_a, **_k):
        raise error

    monkeypatch.setattr(settings_api, "llm_call", fail)
    configure_llm(admin)
    r = admin.post("/settings/llm/test")
    assert r.status_code == 200 and not r.json()["ok"] and r.json()["reason"] == reason
    assert SECRET not in r.text and "/srv" not in r.text and SECRET not in caplog.text
    assert events.recent(pg.conn, event="settings_test")[0]["outcome"] == "failure"
    items = {i["id"]: i for i in admin.get("/setup/status").json()["items"]}
    assert not items["llm_tested"]["done"]


def test_splunk_test_reports_each_token_version_and_tls(admin, monkeypatch):
    seen = []

    def fake(target, token, timeout):
        seen.append((target.splunk_host, target.splunk_port, token))
        return {"version": "10.2.1", "cim_installed": False}

    monkeypatch.setattr(settings_api, "splunk_call", fake)
    configure_splunk(admin)
    r = admin.post("/settings/splunk/test").json()
    assert r["ok"] and r["version"] == "10.2.1" and r["version_supported"] is True
    assert r["tls_verify"] is False and r["cim_installed"] is False
    assert seen == [
        ("sandbox.example.com", 8089, TOKEN),
        ("sandbox.example.com", 8089, TOKEN + "x"),
    ]
    items = {i["id"]: i for i in admin.get("/setup/status").json()["items"]}
    assert items["splunk_tested"]["done"]


def test_splunk_test_without_tokens_and_unreachable(admin, monkeypatch):
    assert admin.post("/settings/splunk/test").status_code == 409  # no host
    put(admin, "splunk", {"host": "sandbox.example.com"}, environment="lab")
    r = admin.post("/settings/splunk/test").json()
    assert not r["ok"] and r["tokens"]["search"]["reason"] == "not_set"
    configure_splunk(admin)
    r = admin.post("/settings/splunk/test").json()  # conftest: every call raises OSError
    assert r["tokens"]["deploy"]["reason"] == "unreachable" and TOKEN not in str(r)


# --- session expiry --------------------------------------------------------------------------


def _last_seen(pg, user_id):
    return pg.conn.execute(
        "SELECT last_seen_at, expires_at FROM sessions WHERE user_id = %s AND revoked_at IS NULL",
        (user_id,),
    ).fetchone()


def test_polling_me_does_not_extend_but_extend_and_other_requests_do(admin, pg):
    uid = admin.user["id"]
    pg.conn.execute(
        "UPDATE sessions SET last_seen_at = now() - interval '10 minutes' WHERE user_id = %s",
        (uid,),
    )
    before = _last_seen(pg, uid)
    me = admin.get("/auth/me").json()
    assert _last_seen(pg, uid) == before
    assert me["absolute_expires_at"] == before["expires_at"].isoformat()
    assert me["idle_expires_at"] < admin.get("/auth/me").json()["absolute_expires_at"]
    r = admin.post("/auth/session/extend").json()
    after = _last_seen(pg, uid)
    assert after["last_seen_at"] > before["last_seen_at"]
    assert after["expires_at"] == before["expires_at"]  # the absolute limit never moves
    assert r["idle_expires_at"] > me["idle_expires_at"]
    pg.conn.execute(
        "UPDATE sessions SET last_seen_at = now() - interval '10 minutes' WHERE user_id = %s",
        (uid,),
    )
    admin.get("/runs")  # any other request counts as activity
    assert _last_seen(pg, uid)["last_seen_at"] > before["last_seen_at"]


def test_an_idle_session_cannot_be_extended(admin, pg):
    pg.conn.execute(
        "UPDATE sessions SET last_seen_at = now() - interval '2 hours' WHERE user_id = %s",
        (admin.user["id"],),
    )
    assert admin.post("/auth/session/extend").status_code == 401


def test_extend_refuses_an_api_token(app, pg):
    user = make_user(pg.conn, "tokenuser", "viewer")
    from parsemaxxing.auth.model import Principal, Role

    p = Principal(str(user["id"]), "tokenuser", Role.VIEWER, "session", "full", "x")
    raw, _ = Auth(pg.conn, AuthSettings()).create_token(p, "ci", Role.VIEWER, 5, "t")
    with api_client(app) as c:
        r = c.post("/auth/session/extend", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 403


# --- admin: MFA reset and unlock -------------------------------------------------------------


def _give_mfa(pg, kek, user_id):
    sid = Vault(pg.conn, kek).put(PLATFORM, f"auth.totp.{user_id}", "JBSWY3DPEHPK3PXP", "t")
    pg.conn.execute(
        "INSERT INTO user_mfa (user_id, secret_id, confirmed_at) VALUES (%s, %s, now())",
        (user_id, sid),
    )
    pg.conn.execute(
        "INSERT INTO recovery_codes (user_id, code_hash) VALUES (%s, %s)",
        (user_id, hashlib.sha256(str(user_id).encode()).hexdigest()),
    )


def test_admin_resets_another_users_mfa(admin, viewer, pg, kek):
    uid = str(viewer.user["id"])
    _give_mfa(pg, kek, uid)
    r = admin.post(f"/auth/users/{uid}/mfa/reset")
    assert r.status_code == 200 and r.json()["mfa"] is False
    assert viewer.get("/auth/me").status_code == 401  # their sessions ended
    assert not pg.conn.execute("SELECT 1 FROM recovery_codes WHERE user_id = %s", (uid,)).fetchall()
    assert events.recent(pg.conn, event="mfa_reset")[0]["user_id"] == uuid.UUID(uid)
    assert admin.post(f"/auth/users/{uid}/mfa/reset").status_code == 409  # replay
    assert admin.post(f"/auth/users/{admin.user['id']}/mfa/reset").status_code == 409  # self
    assert admin.post(f"/auth/users/{uuid.uuid4()}/mfa/reset").status_code == 404


def test_admin_unlocks_a_locked_user_including_the_directory_identity(admin, pg):
    user = make_user(pg.conn, "locked1", "viewer")
    pg.conn.execute(
        "INSERT INTO users (id, username, role, source, directory_id) VALUES"
        " (%s, 'dir.user', 'viewer', 'ldap', 'entry-uuid-1')",
        (uuid.uuid4(),),
    )
    for key in (_key("user", "locked1"), _key("dir", "entry-uuid-1"), _key("ip", "192.0.2.5")):
        pg.conn.execute(
            "INSERT INTO auth_throttle (key, failures, locked_until)"
            " VALUES (%s, 9, now() + interval '1 hour')",
            (key,),
        )
    listed = {u["username"]: u for u in admin.get("/auth/users").json()}
    assert listed["locked1"]["locked"] and listed["dir.user"]["locked"]
    assert not listed["root"]["locked"]
    assert admin.post(f"/auth/users/{user['id']}/unlock").json()["locked"] is False
    assert admin.post(f"/auth/users/{listed['dir.user']['id']}/unlock").status_code == 200
    listed = {u["username"]: u for u in admin.get("/auth/users").json()}
    assert not listed["locked1"]["locked"] and not listed["dir.user"]["locked"]
    keys = {r["key"] for r in pg.conn.execute("SELECT key FROM auth_throttle").fetchall()}
    assert keys == {_key("ip", "192.0.2.5")}  # a shared client IP is not the account's
    assert len(events.recent(pg.conn, event="user_unlock")) == 2
    assert admin.post(f"/auth/users/{uuid.uuid4()}/unlock").status_code == 404


# --- setup checklist -------------------------------------------------------------------------


def test_checklist_and_kek_acknowledgement(app, admin, viewer, pg, kek):
    status = viewer.get("/setup/status").json()
    items = {i["id"]: i for i in status["items"]}
    assert not status["complete"] and items["admin_created"]["done"]
    assert not items["admin_mfa"]["done"] and items["admin_mfa"]["admins_without_mfa"] == 1
    assert items["llm_tested"]["blocked"] and items["production_environment"]["planned"]
    assert viewer.post("/setup/kek-backup-acknowledged").status_code == 403
    assert admin.post("/setup/kek-backup-acknowledged").status_code == 200
    admin.post("/setup/kek-backup-acknowledged")  # replay: no second row
    assert len(events.recent(pg.conn, event="kek_backup_acknowledged")) == 1
    items = {i["id"]: i for i in admin.get("/setup/status").json()["items"]}
    assert items["kek_backup_acknowledged"]["done"]
    app.state.kek = lambda: Kek(os.urandom(32))  # a different KEK re-opens the item
    items = {i["id"]: i for i in admin.get("/setup/status").json()["items"]}
    assert not items["kek_backup_acknowledged"]["done"]


def test_checklist_complete(admin, pg, kek, monkeypatch):
    monkeypatch.setattr(settings_api, "llm_call", lambda *a: {"tokens": 1})
    monkeypatch.setattr(settings_api, "splunk_call", lambda *a: {"version": "10.2.0"})
    _give_mfa(pg, kek, admin.user["id"])
    configure_llm(admin)
    configure_splunk(admin)
    admin.post("/settings/llm/test")
    admin.post("/settings/splunk/test")
    status = admin.post("/setup/kek-backup-acknowledged").json()
    assert status["complete"], status


# --- Security health -------------------------------------------------------------------------


def test_security_health_checks(app, admin, pg, tmp_path):
    kek_file = tmp_path / "kek"
    kek_file.write_text("x")
    kek_file.chmod(0o644)
    app.state.kek_path = kek_file
    app.state.environ = {"LLM_API_KEY": "your-meta-api-key-here"}
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "pmx-20260101T000000Z.dump.age").write_bytes(b"x")
    (backups / "pmx-20261399T000000Z.dump.age").write_bytes(b"x")  # no date: ignored
    app.state.backups_dir = backups
    body = admin.get("/security/health").json()
    checks = {c["id"]: c for c in body["checks"]}
    assert body["status"] == "fail"
    assert checks["kek_file"]["status"] == "fail"
    assert checks["vault_kek"]["status"] == "ok"
    assert checks["ledger_chain"]["status"] == "unknown"
    assert checks["splunk_tls_verify"]["status"] == "warn"
    assert checks["local_admins"]["status"] == "warn" and checks["local_admins"]["count"] == 1
    assert checks["admins_without_mfa"]["usernames"] == ["root"]
    assert checks["placeholders"]["names"] == ["LLM_API_KEY"]
    assert "your-meta-api-key-here" not in str(body)
    assert checks["backup_age"]["status"] == "warn"
    kek_file.chmod(0o400)
    body = admin.post("/security/health/verify").json()
    checks = {c["id"]: c for c in body["checks"]}
    assert checks["kek_file"]["status"] == "ok"
    assert checks["ledger_chain"]["status"] == checks["auth_events_chain"]["status"] == "ok"
    assert checks["ledger_chain"]["checked_at"]
    assert events.recent(pg.conn, event="integrity_verify")[0]["outcome"] == "success"


def test_security_health_flags_a_tampered_audit_chain(admin, pg):
    pg.conn.execute("ALTER TABLE auth_events DISABLE TRIGGER auth_events_no_update")
    try:
        pg.conn.execute(
            "UPDATE auth_events SET actor = 'mallory' WHERE id = (SELECT min(id) FROM auth_events)"
        )
    finally:
        pg.conn.execute("ALTER TABLE auth_events ENABLE TRIGGER auth_events_no_update")
    checks = {c["id"]: c for c in admin.post("/security/health/verify").json()["checks"]}
    assert checks["auth_events_chain"]["status"] == "fail"


def test_security_health_unknown_backup_dir_and_tokens_expiring(admin, pg):
    from parsemaxxing.auth.model import Principal, Role

    p = Principal(str(admin.user["id"]), "root", Role.ADMIN, "session", "full", "x")
    Auth(pg.conn, AuthSettings()).create_token(p, "soon", Role.VIEWER, 3, "t")
    checks = {c["id"]: c for c in admin.get("/security/health").json()["checks"]}
    assert checks["backup_age"]["status"] == "unknown"
    assert checks["tokens_expiring"]["count"] == 1
    needs = admin.get("/needs-you").json()["items"]
    assert [i["days_left"] for i in needs if i["kind"] == "token_expiring"] == [3]


# --- About, Needs you, search ----------------------------------------------------------------


def test_about(viewer):
    body = viewer.get("/about").json()
    assert "009_app_shell.sql" in body["migrations"]["applied"]
    assert body["migrations"]["pending"] == []
    assert body["commit"] == "unknown" and body["version"]
    assert body["third_party_notices"] == "THIRD_PARTY_NOTICES.md"


def _job(pg, job, status, name="fw.log"):
    pg.enqueue(job, f"k:{job}", job * 8, "/x", {"file_name": name})
    pg.conn.execute("UPDATE jobs SET status = %s WHERE id = %s", (status, job))


def test_needs_you_by_role(admin, viewer, pg):
    _job(pg, "aaaa1111", "profile_review")
    _job(pg, "bbbb2222", "awaiting_approval")
    _job(pg, "cccc3333", "stage_failed")
    _job(pg, "dddd4444", "error")
    pg.conn.execute("UPDATE jobs SET updated_at = now() - interval '2 days' WHERE id = 'dddd4444'")
    v = viewer.get("/needs-you").json()["items"]
    assert {(i["kind"], i["job"]) for i in v} == {
        ("profile_review", "aaaa1111"),
        ("awaiting_approval", "bbbb2222"),
        ("run_failed", "cccc3333"),
    }
    assert not any(i["actionable"] for i in v)
    a = admin.get("/needs-you").json()["items"]
    assert next(i for i in a if i["kind"] == "profile_review")["actionable"]
    assert any(i["kind"] == "setup_incomplete" for i in a)


def test_search_runs_and_addons_with_literal_wildcards(viewer, pg):
    _job(pg, "eeee5555", "done", "acme_vpn.json")
    _job(pg, "ffff6666", "done", "other.log")
    pg.conn.execute(
        "INSERT INTO tas (app, sourcetype, vendor, product, owner_job, current_version)"
        " VALUES ('TA-parsemaxxing-acme-vpn', 'acme:vpn', 'acme', 'vpn', 'eeee5555', '1.0.0')"
    )
    r = viewer.get("/search", params={"q": "vpn"}).json()["results"]
    assert {x.get("job") or x.get("app") for x in r} == {"eeee5555", "TA-parsemaxxing-acme-vpn"}
    assert viewer.get("/search", params={"q": "%"}).json()["results"] == []
    assert viewer.get("/search", params={"q": "x" * 101}).status_code == 422


def test_shell_routes_role_matrix_spot_checks(app, pg):
    """The route matrix in tests/auth covers every route; these are the admin-only reads."""
    with api_client(app) as c:
        sign_in(c, pg.conn, "spot", "viewer")
        assert c.get("/security/health").status_code == 403
        assert c.get("/settings/export").status_code == 403
        assert c.put("/settings/run", json={"values": {}, "expected_version": 0}).status_code == 403
        assert c.post("/settings/llm/test").status_code == 403
        assert c.get("/setup/status").status_code == 200
        assert c.get("/about").status_code == 200
    with api_client(app) as anon:
        assert anon.get("/needs-you").status_code == 401
        assert anon.get("/settings/groups").status_code == 401


def test_scope_helper_rejects_clients(pg):
    """Phase 17: scopes come from the environments table; lab has no clients."""
    with pytest.raises(Exception):  # noqa: B017 - HTTPException
        settings_api._scope(pg, "lab", "acme")
    with pytest.raises(Exception):  # noqa: B017 - HTTPException
        settings_api._scope(pg, "nowhere", "")
    assert settings_api._scope(pg, "lab", "") == Scope("lab")


# --- appsec review fixes (H1, H2, M1-M3, L1-L7) ----------------------------------------------


def test_llm_endpoint_change_needs_the_key_again(admin):
    """H1: a new base URL with the stored key would send the key there on the next test."""
    configure_llm(admin)
    r = put(admin, "llm", {"base_url": "https://attacker.example.net/v1"})
    assert r.status_code == 422 and "API key again" in r.json()["error"]["message"]
    body = admin.get("/settings/llm").json()["fields"]
    assert body["base_url"]["value"] == "https://llm.example.com/v1"  # rolled back
    r = put(admin, "llm", {"base_url": "https://llm2.example.com/v1", "api_key": "new-key-1234"})
    assert r.status_code == 200
    assert put(admin, "llm", unset=["base_url"]).status_code == 422  # a reset is a change too


def test_splunk_endpoint_change_needs_both_tokens(admin):
    configure_splunk(admin)
    for values in (
        {"host": "other.example.net"},
        {"port": 9089},
        {"host": "other.example.net", "search_token": TOKEN},
    ):
        r = put(admin, "splunk", values, environment="lab")
        assert r.status_code == 422 and "both Splunk tokens" in r.json()["error"]["message"]
    # a platform port change moves the lab endpoint too; its tokens cannot be re-entered there
    assert put(admin, "splunk", {"port": 9089}).status_code == 422
    ok = put(
        admin,
        "splunk",
        {"host": "other.example.net", "search_token": "t-1", "deploy_token": "t-2"},
        environment="lab",
    )
    assert ok.status_code == 200


def test_endpoint_change_refused_when_the_secret_comes_from_the_environment(app, admin):
    configure_llm(admin)
    app.state.environ = {"LLM_API_KEY": "env-key-value"}
    r = put(admin, "llm", {"base_url": "https://attacker.example.net/v1"})
    assert r.status_code == 422 and "LLM_API_KEY" in r.json()["error"]["message"]
    assert "env-key-value" not in r.text


def test_endpoint_without_stored_secrets_can_be_set(admin):
    r = put(admin, "splunk", {"host": "sandbox.example.com"}, environment="lab")
    assert r.status_code == 200  # nothing stored, nothing to leak


def test_import_never_changes_an_endpoint(admin):
    configure_llm(admin)
    doc = admin.get("/settings/export").json()
    doc["groups"]["llm"]["values"]["base_url"] = "https://attacker.example.net/v1"
    r = admin.post("/settings/import/plan", json={"doc": doc})
    assert r.status_code == 422 and "llm.base_url" in r.json()["error"]["message"]
    del doc["groups"]["llm"]["values"]["base_url"]  # an unset is refused as well
    assert admin.post("/settings/import/plan", json={"doc": doc}).status_code == 422


@pytest.mark.parametrize(
    ("group", "values", "env"),
    [
        ("llm", {"base_url": "http://169.254.169.254/latest", "api_key": "k-123456"}, None),
        ("llm", {"base_url": "http://[fd00:ec2::254]/v1", "api_key": "k-123456"}, None),
        ("llm", {"base_url": "http://metadata.google.internal/v1", "api_key": "k-1"}, None),
        ("splunk", {"host": "100.100.100.200"}, "lab"),
        ("splunk", {"host": "169.254.10.1"}, "lab"),
        ("splunk", {"host": "::ffff:169.254.169.254"}, "lab"),
        ("splunk", {"host": "METADATA.google.internal."}, "lab"),
    ],
)
def test_metadata_endpoints_are_refused(admin, group, values, env):
    body = {"environment": env} if env else {}
    r = put(admin, group, values, **body)
    assert r.status_code == 422, r.text


def _admin_token(app, pg, admin):
    from parsemaxxing.auth.model import Principal, Role

    p = Principal(str(admin.user["id"]), "root", Role.ADMIN, "session", "full", "x")
    raw, _ = Auth(pg.conn, AuthSettings()).create_token(p, "ci", Role.ADMIN, 5, "t")
    return raw


def test_settings_writes_need_a_session_not_a_token(app, pg, admin):
    """H2: an admin API token can read but not change settings or run the tests."""
    headers = {"Authorization": f"Bearer {_admin_token(app, pg, admin)}"}
    doc = {"format": "parsemaxxing-settings/1", "scope": {}, "groups": {}}
    with api_client(app) as c:
        assert c.get("/settings/llm", headers=headers).status_code == 200
        for method, path, body in (
            ("PUT", "/settings/run", {"values": {}, "expected_version": 0}),
            ("GET", "/settings/export", None),
            ("POST", "/settings/import/plan", {"doc": doc}),
            ("POST", "/settings/import/apply", {"doc": doc, "plan": "0" * 64}),
            ("POST", "/settings/llm/test", None),
            ("POST", "/settings/splunk/test", None),
            ("POST", "/setup/kek-backup-acknowledged", None),
            ("POST", "/security/health/verify", None),
        ):
            r = c.request(method, path, json=body, headers=headers)
            assert r.status_code == 403, (method, path, r.status_code)


def test_auth_settings_need_the_current_password(admin, pg):
    from conftest import TEST_PASSWORD

    r = put(admin, "auth", {"require_mfa_admins": False})
    assert r.status_code == 422 and "current password" in r.json()["error"]["message"]
    wrong = put(admin, "auth", {"require_mfa_admins": False}, current_password="not-it-123456")
    assert wrong.status_code == 403
    ok = put(admin, "auth", {"require_mfa_admins": False}, current_password=TEST_PASSWORD)
    assert ok.status_code == 200
    doc = admin.get("/settings/export").json()
    doc["groups"]["auth"]["values"]["require_mfa_admins"] = True
    plan = admin.post("/settings/import/plan", json={"doc": doc}).json()["plan"]
    r = admin.post("/settings/import/apply", json={"doc": doc, "plan": plan})
    assert r.status_code == 422  # an import that touches auth needs the password too
    r = admin.post(
        "/settings/import/apply",
        json={"doc": doc, "plan": plan, "current_password": TEST_PASSWORD},
    )
    assert r.status_code == 200


def test_secret_rotation_bumps_the_version_and_is_in_history(admin, pg):
    """M1: two rotations from the same read: the second is a conflict."""
    v = configure_llm(admin).json()["version"]
    assert put(admin, "llm", {"api_key": "rotated-key-0001"}, version=v).status_code == 200
    assert put(admin, "llm", {"api_key": "rotated-key-0002"}, version=v).status_code == 409
    rows = pg.conn.execute(
        "SELECT action, redacted FROM settings_history WHERE grp = 'llm' AND field = 'api_key'"
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert rows == {"action": "secret_changed", "redacted": True}


def test_viewers_do_not_see_ldap_auth_or_vault_history(admin, viewer):
    """M2"""
    configure_llm(admin)
    put(admin, "ui", {"default_theme": "dark"})
    groups = {r["group"] for r in viewer.get("/settings/history", params={"all_scopes": 1}).json()}
    assert "vault" not in groups and "llm" in groups and "ui" in groups
    assert viewer.get("/settings/history", params={"group": "vault"}).json() == []
    seen = {r["group"] for r in admin.get("/settings/history", params={"all_scopes": 1}).json()}
    assert "vault" in seen


def test_background_polls_do_not_keep_a_session_alive(admin, pg):
    """M3: a page left open with polling goes idle."""
    uid = admin.user["id"]
    pg.conn.execute(
        "UPDATE sessions SET last_seen_at = now() - interval '10 minutes' WHERE user_id = %s",
        (uid,),
    )
    before = _last_seen(pg, uid)["last_seen_at"]
    for path in ("/runs", "/needs-you", "/settings/llm"):
        assert admin.get(path, headers={"X-Pmx-Background": "1"}).status_code == 200
    assert _last_seen(pg, uid)["last_seen_at"] == before
    pg.conn.execute(
        "UPDATE sessions SET last_seen_at = now() - interval '31 minutes' WHERE user_id = %s",
        (uid,),
    )
    assert admin.get("/runs", headers={"X-Pmx-Background": "1"}).status_code == 401


def test_settings_body_limit_and_bad_import_shapes(admin):
    """L2: 1 MB cap; a malformed document is a 422, never a 500."""
    big = {"values": {"model": "x" * (1024 * 1024)}, "expected_version": 0}
    assert admin.put("/settings/llm", json=big).status_code == 413
    for doc in ({"groups": "x"}, {"format": "parsemaxxing-settings/1", "scope": {}, "groups": 1}):
        assert admin.post("/settings/import/plan", json={"doc": doc}).status_code == 422


def test_plan_is_bound_to_its_scope(admin):
    """L1: the same diff for another scope is another plan."""
    from parsemaxxing.settings import Change

    changes = [Change("splunk", "test_index", "pmx_a", "pmx_b")]
    lab = settings_api._plan_hash(Scope("lab"), changes)
    assert lab != settings_api._plan_hash(PLATFORM, changes)
    assert lab == settings_api._plan_hash(Scope("lab"), list(changes))


def test_vault_errors_are_503(app, admin):
    """L4: a wrong KEK is "cannot open the vault", not an internal error."""
    configure_llm(admin)
    app.state.kek = lambda: Kek(os.urandom(32))
    r = put(admin, "llm", {"api_key": "another-key-123"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "unavailable"


def test_refused_changes_are_audited(admin, pg):
    """L5: the refusal is on record although its transaction rolled back."""
    put(admin, "run", {"max_attempts": 999})
    row = events.recent(pg.conn, event="settings_change")[0]
    assert row["outcome"] == "failure" and row["detail"]["status"] == 422
    assert row["detail"]["fields"] == ["max_attempts"]


def test_unreadable_settings_are_unknown_not_500(app, admin):
    """L6: an environment value that no longer validates."""
    app.state.environ = {"SPLUNK_PORT": "not-a-port"}
    items = {i["id"]: i for i in admin.get("/setup/status").json()["items"]}
    assert items["splunk_configured"]["unknown"] and items["splunk_tested"]["unknown"]
    assert admin.get("/needs-you").status_code == 200
    assert admin.get("/security/health").status_code == 200
    r = admin.get("/settings/splunk", params={"environment": "lab"})
    assert r.status_code == 409 and "SPLUNK_PORT" in r.json()["error"]["message"]


def test_search_and_verify_are_rate_limited(admin, monkeypatch):
    """L7"""
    from parsemaxxing.api import shell

    monkeypatch.setattr(shell, "_hits", {})
    monkeypatch.setitem(shell.RATE_LIMITS, "search", (3, 60.0))
    codes = [admin.get("/search", params={"q": "a"}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    codes = [admin.post("/security/health/verify").status_code for _ in range(4)]
    assert (
        codes[-1] == 429 and int(admin.post("/security/health/verify").headers["retry-after"]) > 0
    )
