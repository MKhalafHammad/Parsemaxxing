"""CIM library and spec bundle storage (design 7.16, 7.12; migration 013): uploads land in the
write-once package store and insert-only tables, hostile uploads leave nothing behind, a
version's catalog comes from the library (or the environment's modified definitions when the
admin chose them), and the key table comes from the stored bundle. Needs PostgreSQL.

Written to the Phase 17c contract while orchestrator/cim_library.py and orchestrator/specs.py
are built in parallel; skipped until they exist."""

import random

import psycopg
import pytest
from cim_helpers import cim_package, hostile_package, model_json, spec_bundle

cim_library = pytest.importorskip("parsemaxxing.orchestrator.cim_library")
library = pytest.importorskip("parsemaxxing.cim_spec.library")
from parsemaxxing.ta_store import PackageStore  # noqa: E402

BY = "qa-admin"
FIRST = "sha256"  # the engine's connections return dict rows


def fresh_version() -> str:
    """A version no other test used: the tables are insert-only, so tests never clean them."""
    rng = random.SystemRandom()
    return f"8.{rng.randint(100, 9999)}.{rng.randint(0, 9999)}"


@pytest.fixture
def store(tmp_path):
    return PackageStore(tmp_path / "store")


def test_upload_stores_the_bytes_and_every_model(pg, store):
    version = fresh_version()
    data = cim_package(version)
    pkg = library.read_package(data)
    cim_library.upload(pg.conn, store, data, BY)
    row = pg.conn.execute(
        "SELECT sha256, size, uploaded_by, models FROM cim_packages WHERE version = %s",
        (version,),
    ).fetchone()
    assert tuple(row.values()) == (pkg.sha256, len(data), BY, len(pkg.models))
    rows = {
        r["model"]: r["sha256"]
        for r in pg.conn.execute(
            "SELECT model, sha256 FROM cim_models WHERE version = %s", (version,)
        ).fetchall()
    }
    assert rows == {name: m.sha256 for name, m in pkg.models.items()}
    assert any(store.get(k) == data for k in store.keys())


def test_a_second_upload_of_a_version_never_overwrites_the_first(pg, store):
    version = fresh_version()
    first = cim_package(version)
    cim_library.upload(pg.conn, store, first, BY)
    other = cim_package(version, extras=False)  # same version, different bytes
    with pytest.raises(Exception):  # noqa: B017 - refused, whatever the error type
        cim_library.upload(pg.conn, store, other, BY)
    if pg.conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        pg.conn.rollback()
    sha = pg.conn.execute(
        "SELECT sha256 FROM cim_packages WHERE version = %s", (version,)
    ).fetchone()[FIRST]
    assert sha == library.read_package(first).sha256


@pytest.mark.parametrize("kind", ["traversal", "symlink", "oversized", "version_9", "no_app_conf"])
def test_a_hostile_upload_leaves_nothing_behind(pg, store, kind):
    before = pg.conn.execute("SELECT count(*) AS n FROM cim_packages").fetchone()["n"]
    with pytest.raises(library.CimPackageRefused):
        cim_library.upload(pg.conn, store, hostile_package(kind), BY)
    if pg.conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        pg.conn.rollback()
    assert pg.conn.execute("SELECT count(*) AS n FROM cim_packages").fetchone()["n"] == before
    assert list(store.keys()) == []


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE cim_packages SET sha256 = 'x' WHERE version = %s",
        "DELETE FROM cim_packages WHERE version = %s",
        "UPDATE cim_models SET sha256 = 'x' WHERE version = %s",
        "DELETE FROM cim_models WHERE version = %s",
    ],
)
def test_library_tables_are_insert_only(pg, store, sql):
    version = fresh_version()
    cim_library.upload(pg.conn, store, cim_package(version), BY)
    with pytest.raises(psycopg.Error):
        with pg.conn.transaction():
            pg.conn.execute(sql, (version,))


def test_catalog_for_uses_exactly_the_same_version(pg, store):
    version = fresh_version()
    data = cim_package(version)
    cim_library.upload(pg.conn, store, data, BY)
    cat = cim_library.catalog_for(pg.conn, version)
    assert cat is not None and cat.source == "library" and cat.version == version
    assert {m: cat.definition_hash(m) for m in cat.models()} == {
        n: m.sha256 for n, m in library.read_package(data).models.items()
    }
    major, minor, patch = version.split(".")
    assert cim_library.catalog_for(pg.conn, f"{major}.{minor}.{int(patch) + 1}") is None


def test_catalog_for_uses_modified_definitions_only_when_chosen(pg, store):
    version = fresh_version()
    cim_library.upload(pg.conn, store, cim_package(version), BY)
    raw = model_json("Authentication")
    raw["objects"][0]["fields"].append(
        {"fieldName": "acme_risk", "type": "number", "comment": {"recommended": True}}
    )
    modified = library.normalize_model(raw)
    conn = pg.conn
    conn.execute(
        "INSERT INTO env_cim (environment, installed_version, read_at, source, use_modified)"
        " VALUES ('lab', %s, now(), 'rest', false)"
        " ON CONFLICT (environment) DO UPDATE SET installed_version = EXCLUDED.installed_version,"
        " use_modified = false",
        (version,),
    )
    conn.execute(
        "INSERT INTO env_cim_models (environment, model, sha256, definition, read_at)"
        " VALUES ('lab', 'Authentication', %s, %s, now())"
        " ON CONFLICT (environment, model) DO UPDATE SET sha256 = EXCLUDED.sha256,"
        " definition = EXCLUDED.definition",
        (modified.sha256, psycopg.types.json.Jsonb(library.model_to_dict(modified))),
    )
    plain = cim_library.catalog_for(conn, version, "lab")
    assert plain.source == "library"
    assert "acme_risk" not in plain.known_fields("Authentication")
    conn.execute("UPDATE env_cim SET use_modified = true WHERE environment = 'lab'")
    chosen = cim_library.catalog_for(conn, version, "lab")
    assert chosen.source == "modified"
    assert chosen.definition_hash("Authentication") == modified.sha256
    assert "acme_risk" in chosen.required("Authentication")
    assert chosen.definition_hash("Web") == plain.definition_hash("Web")  # unmodified models


def test_jobs_record_the_cim_version_and_definitions(pg):
    cols = {
        r["column_name"]
        for r in pg.conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'jobs'"
        ).fetchall()
    }
    assert {"cim_version", "cim_definitions"} <= cols


# --- spec bundles ---------------------------------------------------------------------------------


def test_spec_bundle_upload_gives_the_key_table(pg):
    specs = pytest.importorskip("parsemaxxing.orchestrator.specs")
    version = f"10.6.{random.SystemRandom().randint(100, 9999)}"
    specs.upload_bundle(pg.conn, spec_bundle(version, drop=("CHARSET",)), BY)
    table = specs.key_table(pg.conn, version)
    assert table is not None and table.version == version
    assert table.lookup("props", "KV_MODE") is not None
    assert table.lookup("props", "CHARSET") is None
    assert table.lookup("props", "EXTRACT-anything") is not None
    assert table.lookup("props", "MUST_NOT_BREAK_AFTER").deprecated
    assert specs.key_table(pg.conn, "10.6.99999") is None
    with pytest.raises(psycopg.Error):
        with pg.conn.transaction():
            pg.conn.execute("DELETE FROM spec_keys WHERE version = %s", (version,))


@pytest.mark.parametrize("table", ["cim_packages", "cim_models", "spec_bundles", "spec_keys"])
def test_no_library_table_can_be_truncated(pg, table):
    with pytest.raises(psycopg.Error):
        with pg.conn.transaction():
            pg.conn.execute(f"TRUNCATE {table} CASCADE")


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE spec_bundles SET keys = 0 WHERE version = %s",
        "UPDATE spec_bundles SET sha256 = repeat('0', 64) WHERE version = %s",
        "DELETE FROM spec_bundles WHERE version = %s",
        "UPDATE spec_keys SET deprecated = NOT deprecated WHERE version = %s",
        "UPDATE spec_keys SET key = 'CHARSET' WHERE version = %s AND key = 'KV_MODE'",
    ],
)
def test_spec_tables_are_insert_only(pg, sql):
    specs = pytest.importorskip("parsemaxxing.orchestrator.specs")
    version = f"10.6.{random.SystemRandom().randint(100, 9999)}"
    specs.upload_bundle(pg.conn, spec_bundle(version), BY)
    before = specs.key_table(pg.conn, version)
    with pytest.raises(psycopg.Error):
        with pg.conn.transaction():
            pg.conn.execute(sql, (version,))
    after = specs.key_table(pg.conn, version)
    assert after.lookup("props", "KV_MODE") == before.lookup("props", "KV_MODE")


# --- an environment's CIM state (env_status, check_local_changes) -------------------------------


class FakeReader:
    """installed_cim_version / datamodels / install_cim as the lab's SplunkClient."""

    def __init__(self, version=None, models=None):
        self.version, self.models = version, models
        self.installed: list[tuple[bytes, str]] = []

    def installed_cim_version(self):
        return self.version

    def datamodels(self):
        return self.models

    def install_cim(self, path, sha256_expected=None):
        self.installed.append((path.read_bytes(), sha256_expected))
        self.version = library.read_package(path.read_bytes()).version
        return self.version


def production(pg, eid="acme-prod", connected=False) -> str:
    pg.conn.execute(
        "INSERT INTO customers (id, name, created_by, updated_by) VALUES ('acme', 'Acme', 't', 't')"
        " ON CONFLICT DO NOTHING"
    )
    pg.conn.execute(
        "INSERT INTO environments (id, name, kind, model, customer_id, sandbox_id, connected,"
        " created_by, updated_by) VALUES (%s, %s, 'production', 'dedicated', 'acme', 'lab', %s,"
        " 't', 't')",
        (eid, eid, connected),
    )
    return eid


def test_env_status_of_an_unknown_environment_is_a_404(pg):
    from parsemaxxing.environments import store as es

    with pytest.raises(es.Refused) as e:
        cim_library.env_status(pg.conn, {}, "nope")
    assert e.value.status == 404


def test_env_status_before_any_read_is_unknown_never_match(pg):
    pg.conn.execute("UPDATE environments SET cim_version = NULL WHERE id = 'lab'")
    status = cim_library.env_status(pg.conn, {}, "lab")
    assert status["status"] == "unknown" and status["installed_version"] is None
    assert status["block_reason"] is None
    assert status["local_changes"]["checked"] is False
    assert status["local_changes"]["models"] == []


def test_env_status_names_the_reason_local_changes_were_not_checked(pg, store):
    version = fresh_version()
    cim_library.set_installed(pg.conn, "lab", version, BY)
    s = cim_library.env_status(pg.conn, {}, "lab")
    assert s["status"] == "blocked" and s["local_changes"]["reason"] == "no_library_package"
    cim_library.upload(pg.conn, store, cim_package(version), BY)
    s = cim_library.env_status(pg.conn, {}, "lab")
    assert s["status"] == "match" and s["local_changes"]["reason"] == "not_read"
    eid = production(pg)
    pg.conn.execute("UPDATE environments SET cim_version = %s WHERE id = %s", (version, eid))
    s = cim_library.env_status(pg.conn, {}, eid)
    assert s["local_changes"]["reason"] == "no_connection"
    assert s["sandbox"] == {"id": "lab", "cim_version": version, "same": True}
    lab = cim_library.env_status(pg.conn, {}, "lab")
    assert {"id": eid, "name": eid, "cim_version": version, "same": True} in lab["linked"]


def test_env_status_shows_only_its_own_environment(pg, store):
    """Another environment's version, read error and models never appear on this one's tab."""
    mine, theirs = fresh_version(), fresh_version()
    cim_library.upload(pg.conn, store, cim_package(mine), BY)
    other = production(pg, "globex-prod")
    cim_library.set_installed(pg.conn, other, theirs, "someone-else")
    cim_library.set_installed(pg.conn, "lab", mine, BY)
    s = cim_library.env_status(pg.conn, {}, "lab")
    text = repr(s)
    assert theirs not in text.replace(f"'cim_version': '{theirs}'", "")  # only the linked row
    assert "someone-else" not in text


def test_env_status_lists_splunk_versions_with_their_spec_bundle(pg):
    """The tab's Splunk versions block: one row per version among the nodes, with its bundle."""
    specs = pytest.importorskip("parsemaxxing.orchestrator.specs")
    version = f"10.6.{random.SystemRandom().randint(100, 9999)}"
    specs.upload_bundle(pg.conn, spec_bundle(version), BY)
    pg.conn.execute("UPDATE environments SET splunk_version = %s WHERE id = 'lab'", (version,))
    try:
        s = cim_library.env_status(pg.conn, {}, "lab")
    finally:
        pg.conn.execute("UPDATE environments SET splunk_version = NULL WHERE id = 'lab'")
    row = next(v for v in s["splunk_versions"] if v["version"] == version)
    assert row["spec_bundle"] is not None and row["spec_bundle"]["version"] == version


def test_check_local_changes_when_the_data_models_cannot_be_listed(pg, store):
    """Q21: datamodels() gives None (no answer, not "no models"): nothing is reported as the
    same or as missing from the environment; every package model is "unknown"."""
    version = fresh_version()
    cim_library.upload(pg.conn, store, cim_package(version), BY)
    result = cim_library.check_local_changes(pg.conn, "lab", FakeReader(version, None), BY)
    assert result["installed_version"] == version
    changes = cim_library.local_changes(pg.conn, "lab", version)
    assert changes, "every package model must be listed"
    assert {c["result"] for c in changes} == {"unknown"}, changes


def test_check_local_changes_with_an_unreadable_model_is_unknown(pg, store):
    version = fresh_version()
    cim_library.upload(pg.conn, store, cim_package(version), BY)
    models = {"Authentication": None, "Web": model_json("Web")}
    cim_library.check_local_changes(pg.conn, "lab", FakeReader(version, models), BY)
    by = {c["model"]: c["result"] for c in cim_library.local_changes(pg.conn, "lab", version)}
    assert by["Authentication"] == "unknown" and by["Web"] == "same"
    s = cim_library.env_status(pg.conn, {}, "lab")
    assert s["local_changes"]["checked"] and s["local_changes"]["counts"]["unknown"] == 1


def test_a_definition_listed_under_another_name_is_unknown(pg, store):
    """A REST answer that lists Web's definition as Authentication never counts as either."""
    version = fresh_version()
    cim_library.upload(pg.conn, store, cim_package(version), BY)
    models = {"Authentication": model_json("Web")}
    cim_library.check_local_changes(pg.conn, "lab", FakeReader(version, models), BY)
    by = {c["model"]: c["result"] for c in cim_library.local_changes(pg.conn, "lab", version)}
    assert by["Authentication"] == "unknown"


def test_not_installed_is_said_only_after_a_clean_read(pg):
    cim_library.check_local_changes(pg.conn, "lab", FakeReader(None, {}), BY)
    assert cim_library.env_status(pg.conn, {}, "lab")["status"] == "not_installed"


# --- install on the sandbox ------------------------------------------------------------------


def test_install_refuses_a_production_environment(pg, store, tmp_path):
    from parsemaxxing.environments import store as es

    version = fresh_version()
    cim_library.upload(pg.conn, store, cim_package(version), BY)
    eid = production(pg, connected=True)
    reader = FakeReader()
    with pytest.raises(es.Refused) as e:
        cim_library.install_on_sandbox(pg.conn, store, eid, reader, version, BY, tmp_path)
    assert e.value.status == 409 and reader.installed == []


def test_install_refuses_a_version_not_in_the_library(pg, store, tmp_path):
    from parsemaxxing.environments import store as es

    reader = FakeReader()
    with pytest.raises(es.Refused) as e:
        cim_library.install_on_sandbox(pg.conn, store, "lab", reader, fresh_version(), BY, tmp_path)
    assert e.value.status == 409 and reader.installed == []


@pytest.mark.parametrize("status", ["running", "promoting"])
def test_install_refuses_while_a_run_is_active(pg, store, tmp_path, status):
    from parsemaxxing.environments import store as es

    version = fresh_version()
    cim_library.upload(pg.conn, store, cim_package(version), BY)
    pg.enqueue("busy0002", "k:busy2", "e" * 64, "/x.log", {})
    pg.conn.execute("UPDATE jobs SET status = %s WHERE id = 'busy0002'", (status,))
    reader = FakeReader()
    with pytest.raises(es.Refused) as e:
        cim_library.install_on_sandbox(pg.conn, store, "lab", reader, version, BY, tmp_path)
    assert e.value.status == 409 and "busy0002" in e.value.message
    assert reader.installed == []


def test_install_sends_the_stored_bytes_with_their_hash(pg, store, tmp_path):
    version = fresh_version()
    data = cim_package(version)
    up = cim_library.upload(pg.conn, store, data, BY)
    reader = FakeReader(models={})
    out = cim_library.install_on_sandbox(pg.conn, store, "lab", reader, version, BY, tmp_path)
    assert reader.installed == [(data, up["sha256"])]
    assert out["installed_version"] == version and out["sha256"] == up["sha256"]
    assert list(tmp_path.glob("cim-*.tgz")) == []  # the copy is removed
    assert cim_library.env_status(pg.conn, {}, "lab")["status"] == "match"


def test_install_refuses_tampered_store_bytes(pg, store, tmp_path):
    from parsemaxxing.ta_store.store import IntegrityError

    version = fresh_version()
    up = cim_library.upload(pg.conn, store, cim_package(version), BY)
    path = store._path(up["sha256"])
    path.chmod(0o644)
    path.write_bytes(cim_package(version, extras=False))  # a valid package, other bytes
    reader = FakeReader()
    with pytest.raises(IntegrityError):
        cim_library.install_on_sandbox(pg.conn, store, "lab", reader, version, BY, tmp_path)
    assert reader.installed == []
    assert list(tmp_path.glob("cim-*.tgz")) == []
