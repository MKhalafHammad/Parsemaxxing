"""Shared fakes: no real network in tests. Splunk and the model are always faked."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from parsemaxxing.agents.llm import LLMClient
from parsemaxxing.config import Secrets, Settings

FIXTURES = Path(__file__).parents[1] / "parsemaxxing" / "generator" / "fixtures"


def settings(tmp_path: Path, ceiling: int = 100_000) -> Settings:
    return Settings(
        llm_base_url="https://llm.example.com/v1",
        llm_model="test-model",
        splunk_host="splunk.example.com",
        splunk_port=8089,
        secrets=Secrets.static(
            llm_api_key="test-key",
            splunk_search_token="search-token",
            splunk_deploy_token="deploy-token",
        ),
        packages_dir=tmp_path,
        test_index="pmx_test",
        run_token_ceiling=ceiling,
    )


def completion(content: str, finish: str = "stop", tokens: int = 100):
    usage = SimpleNamespace(prompt_tokens=tokens // 2, completion_tokens=tokens - tokens // 2)
    choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish)
    return SimpleNamespace(choices=[choice], usage=usage)


class FakeOpenAI:
    """Replies with each queued item in turn; an item is a dict (JSON reply) or a completion."""

    def __init__(self, replies: list):
        self.replies = list(replies)
        self.requests: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        item = self.replies.pop(0)
        return completion(json.dumps(item)) if isinstance(item, dict) else item


def fake_llm(tmp_path: Path, replies: list, ceiling: int = 100_000) -> LLMClient:
    return LLMClient(settings(tmp_path, ceiling), client=FakeOpenAI(replies))


PROFILE = {
    "format": "json",
    "multiline": False,
    "timestamp_example": "2026-10-20T08:00:46+00:00",
    "timestamp_format_candidates": ["%Y-%m-%dT%H:%M:%S%:z"],
    "timezone_in_timestamp": True,
    "timezone_hint": None,
    "vendor": "Acme",
    "product": "VPN Gateway",
    "sourcetype": "acme:vpn",
    "event_categories": ["auth", "session"],
    "fields": [{"name": "user", "coverage": 1.0}],
    "cim_targets": ["Authentication"],
}


def proposal(tz: str | None = None, line_breaker: str = "([\\r\\n]+)") -> dict:
    return {
        "should_linemerge": False,
        "line_breaker": line_breaker,
        "time_prefix": '"time":"',
        "time_format": "%Y-%m-%dT%H:%M:%S%:z",
        "max_timestamp_lookahead": 32,
        "tz": tz,
        "truncate": None,
        "rationale": "one JSON object per line",
    }


class FakeSplunk:
    """Records calls; each ingest makes the next queued event list visible for that sourcetype."""

    def __init__(self, per_attempt: list[list[tuple[int, str]]], warnings=None):
        self.per_attempt = list(per_attempt)
        self.warnings = warnings or []
        self.installed: list = []
        self.uninstalled: list[str] = []
        self.ingested: list[tuple[str, str]] = []
        self.data: dict[str, list[tuple[int, str]]] = {}

    def install(self, pkg, promotion=False):
        self.installed.append(pkg)

    def uninstall(self, app):
        self.uninstalled.append(app)

    def transforms_exist(self, names):
        return [n for n in names if n in getattr(self, "existing_transforms", set())]

    def props_exist(self, sourcetype):
        return sourcetype in getattr(self, "existing_props", set())

    def app_exists(self, app):
        return app in getattr(self, "existing_apps", set())

    def ingest(self, index, sourcetype, body, source):
        self.ingested.append((index, sourcetype))
        if self.per_attempt:
            self.data[sourcetype] = self.per_attempt.pop(0)
        else:  # e.g. the promotion smoke test: one event per line
            self.data[sourcetype] = [(0, ln) for ln in body.splitlines() if ln]

    def count(self, index, sourcetype, source=None):
        return len(self.data.get(sourcetype, []))

    def wait_stable(self, index, sourcetype, source=None):
        return self.count(index, sourcetype)

    def events(self, index, sourcetype):
        return self.data.get(sourcetype, [])

    def events_with_indextime(self, index, sourcetype, source=None):
        return [(e, e + 86400 * 7, raw) for e, raw in self.events(index, sourcetype)]

    def parser_warnings(self, sourcetype, since, app, caught_up_to):
        if isinstance(self.warnings, Exception):
            raise self.warnings
        return self.warnings


def collect_events():
    """An output that keeps (line, metadata) pairs, the metadata normalized as the worker
    stores it in the ledger."""
    from parsemaxxing.orchestrator import events

    got: list[tuple[str, dict]] = []
    out = events.Structured(lambda line, meta=None: got.append((line, events.normalize(meta))))
    return got, out


def vpn_events(manifest: dict, shift: int = 0) -> list[tuple[int, str]]:
    """The VPN fixture's real lines with their epochs: the TIME_FORMAT check reads the raw."""
    lines = [ln for ln in (FIXTURES / "acme_vpn.json").read_text().splitlines() if ln]
    return [(e + shift, raw) for e, raw in zip(manifest["epochs"], lines, strict=True)]


@pytest.fixture
def manifest() -> dict:
    return json.loads((FIXTURES / "acme_vpn.manifest.json").read_text())


# --- PostgreSQL (Phase 5): a separate test database, skipped if unreachable ------------------


def _test_dsn() -> str | None:
    import os
    from urllib.parse import urlsplit, urlunsplit

    from parsemaxxing.config import REPO, database_url, load_env_file

    if dsn := os.environ.get("PARSEMAXXING_TEST_DSN"):
        return dsn
    load_env_file(REPO / ".env")
    try:
        url = urlsplit(database_url(admin=True))  # tests migrate and reset tables
    except RuntimeError:
        return None
    return urlunsplit(url._replace(path="/parsemaxxing_test"))


@pytest.fixture(scope="session")
def pg_dsn():
    from urllib.parse import urlsplit, urlunsplit

    import psycopg

    from parsemaxxing.ledger import store as db

    dsn = _test_dsn()
    if not dsn:
        pytest.skip("no PostgreSQL configured")
    admin = urlunsplit(urlsplit(dsn)._replace(path="/postgres"))
    try:
        with psycopg.connect(admin, autocommit=True, connect_timeout=3) as conn:
            if not conn.execute(
                "SELECT 1 FROM pg_database WHERE datname = 'parsemaxxing_test'"
            ).fetchone():
                conn.execute("CREATE DATABASE parsemaxxing_test")
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL not reachable")
    with db.connect(dsn) as conn:
        db.migrate(conn)
    return dsn


@pytest.fixture
def pg(pg_dsn):
    """A Store on the test database, emptied of jobs first (the ledger and the registry history
    are append-only, so their rows are removed by disabling the triggers only inside this
    test helper)."""
    from parsemaxxing.ledger import store as db

    conn = db.connect(pg_dsn)
    append_only = ("ledger", "ta_versions", "ta_events", "ta_artifacts", "auth_events")
    with conn.transaction():
        for table in append_only:
            conn.execute(f"ALTER TABLE {table} DISABLE TRIGGER {table}_no_update")
            conn.execute(f"ALTER TABLE {table} DISABLE TRIGGER {table}_no_truncate")
        conn.execute("TRUNCATE ledger, ta_events, ta_artifacts, ta_versions, tas, jobs, usage")
        conn.execute("TRUNCATE llm_assignments, llm_providers")
        conn.execute("TRUNCATE credentials, nodes, environment_customers")
        conn.execute("DELETE FROM env_cim_models")  # CIM state read from lab (Phase 17c)
        conn.execute("DELETE FROM env_cim")
        conn.execute("DELETE FROM environments WHERE sandbox_id IS NOT NULL")
        conn.execute("DELETE FROM environments WHERE id <> 'lab'")
        conn.execute("DELETE FROM customers")
        conn.execute("DELETE FROM settings_groups WHERE environment NOT IN ('', 'lab')")
        conn.execute(
            "TRUNCATE auth_events, sessions, api_tokens, recovery_codes, user_mfa, auth_throttle,"
            " setup_token, users, secrets, vault_kek"
        )
        for table in append_only:
            conn.execute(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_update")
            conn.execute(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_truncate")
        conn.execute("UPDATE settings SET value = 'false'::jsonb WHERE key = 'kill_switch'")
        # LDAP off and no stored data policy unless a test sets them
        conn.execute("DELETE FROM settings_groups WHERE grp IN ('ldap', 'data_policy')")
    # Hosted models are forbidden by default (fail safe); the synthetic fixtures go to the faked
    # hosted v1 provider, so tests allow them at the platform unless they test the policy.
    from parsemaxxing.settings import PLATFORM, DataPolicySettings, SettingsService

    SettingsService(conn, {}).set(
        DataPolicySettings, PLATFORM, {"hosted_models_allowed": True}, "test"
    )
    yield db.Store(conn)
    conn.close()


# --- signed-in API clients (Phase 13) --------------------------------------------------------

TEST_PASSWORD = "synthetic-test-pass-4f8e1c"  # noqa: S105  # gitleaks:allow
WEB_ORIGIN = "http://localhost:3000"


def make_user(conn, username: str, role: str = "admin", password: str = TEST_PASSWORD) -> dict:
    from parsemaxxing.auth.model import Role
    from parsemaxxing.auth.service import Auth
    from parsemaxxing.settings import AuthSettings

    return Auth(conn, AuthSettings()).create_user("test", username, "", Role(role), password)


def sign_in(client, conn, username: str, role: str = "admin") -> dict:
    """Give `client` a full session for a new user (the login flow has its own tests)."""
    from parsemaxxing.auth.policy import SESSION_COOKIE
    from parsemaxxing.auth.service import Auth
    from parsemaxxing.settings import AuthSettings

    user = make_user(conn, username, role)
    raw = Auth(conn, AuthSettings()).new_session(user["id"], "full", "testclient", "pytest")
    client.cookies.set(SESSION_COOKIE, raw)
    return user


def api_client(app):
    """A TestClient as the web proxy calls the engine: https, the custom header and the
    web Origin on every request."""
    from fastapi.testclient import TestClient

    from parsemaxxing.api import app as api

    headers = {api.CSRF_HEADER: "1", "Origin": WEB_ORIGIN}
    return TestClient(app, base_url="https://localhost", headers=headers)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "ldap_integration: needs docker for a real OpenLDAP server (skips without it unless"
        " PARSEMAXXING_LDAP_IT=1)",
    )
    # ldap3 2.9.1 imports pyasn1's deprecated tagMap/typeMap names (auth/README.md: revisit).
    for name in ("tagMap", "typeMap"):
        config.addinivalue_line(
            "filterwarnings", f"ignore:{name} is deprecated:DeprecationWarning:ldap3.utils.asn1"
        )


@pytest.fixture(autouse=True)
def _no_failure_padding(monkeypatch):
    """Failed sign-ins are padded to `failure_min_seconds` (1 s); tests skip the wait. The
    padding tests put the real sleep back."""
    from parsemaxxing.auth import service

    async def no_wait(seconds: float) -> None:
        return None

    monkeypatch.setattr(service, "_sleep", lambda seconds: None)
    monkeypatch.setattr(service, "_asleep", no_wait)


@pytest.fixture(autouse=True)
def _no_network_connection_tests(monkeypatch):
    """The connection tests (POST /settings/llm/test, /settings/splunk/test, the provider
    probe) never leave the test process; tests that need a result replace these again."""
    from parsemaxxing.api import settings_api

    def refuse(*_args, **_kwargs):
        raise OSError("no network in tests")

    monkeypatch.setattr(settings_api, "llm_call", refuse)

    from parsemaxxing.api import llm_api

    monkeypatch.setattr(llm_api, "probe", refuse)
    monkeypatch.setattr(settings_api, "splunk_call", refuse)
