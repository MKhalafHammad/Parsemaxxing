"""Migration 005 (rename): the app role and the tas name CHECK, on fresh and on v1 databases."""

from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from parsemaxxing.ledger import store as db

OLD, NEW = "parsewright_app", "parsemaxxing_app"
JOB = "legacy01"


def _roles(conn) -> set[str]:
    rows = conn.execute("SELECT rolname FROM pg_roles WHERE rolname IN (%s, %s)", (OLD, NEW))
    return {r["rolname"] if isinstance(r, dict) else r[0] for r in rows}


@pytest.fixture
def fresh_db(pg_dsn):
    """A throwaway database in the test cluster (roles are cluster-wide, databases are not)."""
    admin = urlunsplit(urlsplit(pg_dsn)._replace(path="/postgres"))
    name = "parsemaxxing_mig_test"
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {name}")
    yield urlunsplit(urlsplit(pg_dsn)._replace(path=f"/{name}"))
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        if OLD in _roles(conn) and NEW not in _roles(conn):  # a failed test: undo the rename
            conn.execute(f"ALTER ROLE {OLD} RENAME TO {NEW}")


def _apply_v1(conn) -> None:
    """001-004 exactly as a v1 volume applied them, tracked by file name."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
    for path in sorted(db.MIGRATIONS.glob("00[1-4]_*.sql")):
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))


def _insert_ta(conn, app: str) -> None:
    conn.execute(
        "INSERT INTO tas (app, sourcetype, vendor, product, owner_job, current_version)"
        " VALUES (%s, 'acme:fw', 'acme', 'fw', %s, '1.0.0')",
        (app, JOB),
    )


def _check_names(conn) -> None:
    conn.execute(
        "INSERT INTO jobs (id, status, source_key, content_sha256, sample_path)"
        " VALUES (%s, 'done', 'k', %s, 'x') ON CONFLICT DO NOTHING",
        (JOB, "a" * 64),
    )
    _insert_ta(conn, "TA-parsemaxxing-acme-fw")
    for bad in ("TA-acme-fw", "TA-evil-acme-fw", "TA-parsemaxxing-acme-fw__test_x", "x"):
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            _insert_ta(conn, bad)


def _app_role_works(conn) -> None:
    conn.execute(f"SET ROLE {NEW}")
    conn.execute("SELECT count(*) FROM jobs, tas, ta_versions, ta_events, ledger, settings")
    conn.execute("UPDATE tas SET current_version = current_version, updated_at = now()")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
        conn.execute("UPDATE tas SET owner_job = owner_job")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
        conn.execute("TRUNCATE ledger")
    conn.execute("RESET ROLE")


def test_fresh_database_gets_the_new_role_and_names(fresh_db):
    """002 recreates parsewright_app next to the renamed role; 005 leaves only the new one."""
    with db.connect(fresh_db) as conn:
        applied = db.migrate(conn)
        assert "005_rename_to_parsemaxxing.sql" in applied
        assert _roles(conn) == {NEW}
        _check_names(conn)
        _app_role_works(conn)
        assert db.migrate(conn) == []  # idempotent by file name


def test_v1_volume_is_renamed_in_place_and_keeps_legacy_tas(fresh_db):
    with db.connect(fresh_db) as conn:
        conn.execute(f"ALTER ROLE {NEW} RENAME TO {OLD}")  # the cluster as v1 left it
        _apply_v1(conn)
        conn.execute(
            "INSERT INTO jobs (id, status, source_key, content_sha256, sample_path)"
            " VALUES (%s, 'done', 'k', %s, 'x')",
            (JOB, "a" * 64),
        )
        _insert_ta(conn, "TA-parsewright-x-y")
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            _insert_ta(conn, "TA-parsemaxxing-acme-fw")  # 003's CHECK, before 005

        assert db.migrate(conn)[0] == "005_rename_to_parsemaxxing.sql"
        assert _roles(conn) == {NEW}
        assert conn.execute("SELECT app FROM tas").fetchall() == [{"app": "TA-parsewright-x-y"}]
        _check_names(conn)
        _insert_ta(conn, "TA-parsewright-acme-old")  # legacy prefix still accepted
        _app_role_works(conn)


def test_005_is_safe_to_run_twice(fresh_db):
    """Rerun by hand (e.g. after a restore): no error, nothing changes."""
    sql = (db.MIGRATIONS / "005_rename_to_parsemaxxing.sql").read_text(encoding="utf-8")
    with db.connect(fresh_db) as conn:
        db.migrate(conn)
        conn.execute(sql)
        assert _roles(conn) == {NEW}
        _app_role_works(conn)


def test_leftover_old_role_that_cannot_be_dropped_loses_its_login(fresh_db, pg_dsn):
    """Both roles exist and the old one is still granted elsewhere: 005 disables its login."""
    admin = urlunsplit(urlsplit(pg_dsn)._replace(path="/postgres"))
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f"CREATE ROLE {OLD} LOGIN PASSWORD 'synthetic-test-only'")
        conn.execute(f"GRANT CONNECT ON DATABASE postgres TO {OLD}")
    try:
        with db.connect(fresh_db) as conn:
            db.migrate(conn)
            row = conn.execute(
                "SELECT rolcanlogin, rolpassword IS NULL AS nopw FROM pg_authid WHERE rolname = %s",
                (OLD,),
            ).fetchone()
            assert row == {"rolcanlogin": False, "nopw": True}
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f"REVOKE CONNECT ON DATABASE postgres FROM {OLD}")
            conn.execute(f"DROP ROLE IF EXISTS {OLD}")


def test_012_add_on_versions_on_a_fresh_database(fresh_db):
    """Migration 012: the new version columns and their checks, the insert-only ta_artifacts
    table (triggers refuse UPDATE, DELETE and TRUNCATE even for the owner) and the app role's
    SELECT/INSERT-only grant; rerunning the file changes nothing."""
    with db.connect(fresh_db) as conn:
        assert "012_addon_versions.sql" in db.migrate(conn)
        cols = {
            r["column_name"]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'ta_versions'"
            )
        }
        assert {"parent_version", "test_sha256", "changelog", "approved_by"} <= cols
        conn.execute(
            "INSERT INTO jobs (id, status, source_key, content_sha256, sample_path)"
            " VALUES (%s, 'done', 'k', %s, 'x')",
            (JOB, "a" * 64),
        )
        _insert_ta(conn, "TA-parsemaxxing-acme-fw")
        conn.execute(
            "INSERT INTO ta_versions (app, version, job_id, sha256)"
            " VALUES ('TA-parsemaxxing-acme-fw', '1.0.0', %s, %s)",
            (JOB, "b" * 64),
        )
        for bad in (
            "parent_version = 'x'",
            "test_sha256 = 'ABC'",
            "approved_by = repeat('a', 201)",
        ):
            with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
                col, _, value = bad.partition(" = ")
                conn.execute(
                    f"INSERT INTO ta_versions (app, version, job_id, sha256, {col})"  # noqa: S608
                    f" VALUES ('TA-parsemaxxing-acme-fw', '1.0.1', %s, %s, {value})",
                    (JOB, "b" * 64),
                )
        insert = (
            "INSERT INTO ta_artifacts (app, version, kind, sha256, size)"
            " VALUES ('TA-parsemaxxing-acme-fw', %s, %s, %s, %s)"
        )
        conn.execute(insert, ("1.0.0", "promoted", "c" * 64, 10))
        for args, error in (
            (("1.0.0", "promoted", "d" * 64, 10), psycopg.errors.UniqueViolation),
            (("1.0.0", "other", "d" * 64, 10), psycopg.errors.CheckViolation),
            (("1.0.0", "tested", "D" * 64, 10), psycopg.errors.CheckViolation),
            (("1.0.0", "tested", "d" * 64, -1), psycopg.errors.CheckViolation),
            (("9.9.9", "tested", "d" * 64, 1), psycopg.errors.ForeignKeyViolation),
        ):
            with pytest.raises(error), conn.transaction():
                conn.execute(insert, args)
        for sql in (
            "UPDATE ta_artifacts SET size = 1",
            "DELETE FROM ta_artifacts",
            "TRUNCATE ta_artifacts",
            "DELETE FROM ta_versions",
        ):
            with pytest.raises(psycopg.errors.RaiseException), conn.transaction():
                conn.execute(sql)
        conn.execute(f"SET ROLE {NEW}")
        try:
            conn.execute(insert, ("1.0.0", "tested", "e" * 64, 5))
            assert len(conn.execute("SELECT * FROM ta_artifacts").fetchall()) == 2
            for sql in ("UPDATE ta_artifacts SET size = 1", "DELETE FROM ta_artifacts"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                    conn.execute(sql)
        finally:
            conn.execute("RESET ROLE")
        sql = (db.MIGRATIONS / "012_addon_versions.sql").read_text(encoding="utf-8")
        conn.execute(sql)  # idempotent by hand too
        assert len(conn.execute("SELECT * FROM ta_artifacts").fetchall()) == 2
        assert db.migrate(conn) == []
