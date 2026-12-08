"""PostgreSQL job queue, run state and append-only ledger (design "Concurrency").

Every query is parameterised. Every state change is `UPDATE ... WHERE status = <expected>`
with the row count checked, so a replayed or racing request changes nothing.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

MIGRATIONS = Path(__file__).parent / "migrations"
LEASE_S = 120
# Statuses a worker can pick up: new work, resumable work whose lease expired, approvals.
CLAIMABLE = ("queued", "approved")
WORKING = ("running", "promoting")
# Final statuses that free a content hash / a source key for a new job (migration 002).
FREE_CONTENT = ("rejected", "stage_failed", "error", "smoke_failed", "promotion_failed")
FREE_SOURCE = (*FREE_CONTENT, "done")
# Advisory lock keys (cluster-wide): Splunk writes, and a pool of LLM slots.
SPLUNK_WRITE_LOCK = 7001
# Ledger events that belong to no job (migration 013 constraint ledger_platform_events).
PLATFORM_EVENTS = ("cim_installed", "integrity_failed")
LLM_SLOT_BASE = 7100


GENESIS = "0" * 64  # prev_hash of the first ledger row (migration 006, section 5)


def ledger_head(conn: psycopg.Connection) -> str:
    """The newest ledger row as `<id>:<hash>` (an anchor for `ledger verify --expect-head`);
    `-1:<GENESIS>` for an empty ledger."""
    row = conn.execute("SELECT id, hash FROM ledger ORDER BY id DESC LIMIT 1").fetchone()
    return f"{row['id']}:{row['hash']}" if row else f"-1:{GENESIS}"


HEAD = re.compile(r"(-1|\d{1,19}):([0-9a-f]{64})")


def verify_ledger(
    conn: psycopg.Connection, batch: int = 5000, cap: int = 100, expect_head: str | None = None
) -> dict:
    """Walk the ledger hash chain in id order. A row whose hash does not match its content was
    edited (or its id changed: a reorder); a row whose prev_hash is not the previous row's hash
    follows a deleted, inserted or moved row. Returns {"rows", "head", "problems"} (at most
    `cap` problems). A deleted tail is detected only against a head recorded earlier: pass it
    as `expect_head` (`<id>:<hash>` from `ledger_head`), which must still be in the chain."""
    rows, last, problems = 0, GENESIS, []
    if expect_head is not None:
        m = HEAD.fullmatch(expect_head)
        if not m:
            raise ValueError("the expected head is <id>:<64 hex hash> (from `ledger head`)")
        anchor_id, anchor_hash = int(m[1]), m[2]
        if anchor_id >= 0:  # -1 anchors an empty ledger: nothing to find
            row = conn.execute("SELECT hash FROM ledger WHERE id = %s", (anchor_id,)).fetchone()
            if row is None:
                problems.append({"id": anchor_id, "problem": "the expected head row is gone"})
            elif row["hash"] != anchor_hash:
                problems.append({"id": anchor_id, "problem": "the expected head row changed"})
    after = -1
    while True:
        page = conn.execute(
            "SELECT id, prev_hash, hash,"
            " ledger_row_hash(prev_hash, id, job_id, at, event, data) AS expected"
            " FROM ledger WHERE id > %s ORDER BY id LIMIT %s",
            (after, batch),
        ).fetchall()
        if not page:
            return {"rows": rows, "head": {"id": after, "hash": last}, "problems": problems}
        for r in page:
            if r["hash"] != r["expected"]:
                problems.append({"id": r["id"], "problem": "content does not match its hash"})
            if r["prev_hash"] != last:
                problems.append(
                    {"id": r["id"], "problem": "chain broken before this row (removed or moved)"}
                )
            rows, last, after = rows + 1, r["hash"], r["id"]
        del problems[cap:]


class LostLease(RuntimeError):
    """This worker no longer owns the job (lease expired and another worker took it)."""


def connect(dsn: str) -> psycopg.Connection:
    return psycopg.connect(dsn, row_factory=dict_row, autocommit=True, connect_timeout=10)


def set_app_password(conn: psycopg.Connection, password: str) -> None:
    """Give the engine's limited role its password (from POSTGRES_APP_PASSWORD)."""
    from psycopg import sql

    # DDL takes no bound parameters, so the password is quoted by psycopg's sql.Literal; only
    # `parsemaxxing migrate` (the owner account) runs this. The rule targets SQLAlchemy text.
    statement = sql.SQL("ALTER ROLE parsemaxxing_app PASSWORD {}").format(sql.Literal(password))
    conn.execute(statement)  # nosemgrep


def migrate(conn: psycopg.Connection) -> list[str]:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
    done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
    applied = []
    for path in sorted(MIGRATIONS.glob("*.sql")):
        if path.name in done:
            continue
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
        applied.append(path.name)
    return applied


class Store:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    # --- intake ------------------------------------------------------------------------

    def enqueue(
        self,
        job: str,
        source_key: str,
        sha256: str,
        sample_path: str,
        form: dict,
        created_by: str | None = None,
        customer_id: str | None = None,
        sandbox_id: str = "lab",
        kind: str = "build",
    ) -> tuple[str, bool]:
        """Insert a queued job, or return the active job with the same content or source key."""
        try:
            with self.conn.transaction():
                self.conn.execute(
                    "INSERT INTO jobs (id, status, source_key, content_sha256, sample_path, form,"
                    " created_by, customer_id, sandbox_id, kind)"
                    " VALUES (%s, 'queued', %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        job,
                        source_key,
                        sha256,
                        sample_path,
                        Jsonb(form),
                        created_by,
                        customer_id,
                        sandbox_id,
                        kind,
                    ),
                )
                self.event(job, "queued", {"source_key": source_key})
            return job, False
        except psycopg.errors.UniqueViolation:
            # Mirrors the two partial unique indexes exactly (migration 002).
            row = self.conn.execute(
                "SELECT id FROM jobs WHERE (content_sha256 = %s AND NOT (status = ANY(%s)))"
                " OR (source_key = %s AND NOT (status = ANY(%s)))"
                " ORDER BY created_at LIMIT 1",
                (sha256, list(FREE_CONTENT), source_key, list(FREE_SOURCE)),
            ).fetchone()
            if row is None:
                raise
            return row["id"], True

    # --- claiming and leases --------------------------------------------------------------

    def claim(self, worker: str, only: str | None = None) -> dict | None:
        """Atomically take one job: queued or approved, or working with an expired lease."""
        row = self.conn.execute(
            """
            WITH next AS (
                SELECT id, status FROM jobs
                WHERE (status = ANY(%(claimable)s)
                       OR (status = ANY(%(working)s) AND lease_until < now()))
                  AND (%(only)s::text IS NULL OR id = %(only)s)
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE jobs SET
                status = CASE WHEN next.status IN ('approved', 'promoting') THEN 'promoting'
                              ELSE 'running' END,
                worker_id = %(worker)s,
                lease_until = now() + make_interval(secs => %(lease)s),
                updated_at = now()
            FROM next WHERE jobs.id = next.id
            RETURNING jobs.*, next.status AS claimed_from
            """,
            {
                "claimable": list(CLAIMABLE),
                "working": list(WORKING),
                "only": only,
                "worker": worker,
                "lease": LEASE_S,
            },
        ).fetchone()
        if row:
            self.event(row["id"], "claimed", {"worker": worker, "from": row["claimed_from"]})
        return row

    def heartbeat(self, job: str, worker: str) -> None:
        cur = self.conn.execute(
            "UPDATE jobs SET lease_until = now() + make_interval(secs => %s), updated_at = now()"
            " WHERE id = %s AND worker_id = %s AND status = ANY(%s)",
            (LEASE_S, job, worker, list(WORKING)),
        )
        if cur.rowcount != 1:
            raise LostLease(f"{worker} no longer holds {job}")

    def transition(
        self,
        job: str,
        expected: str | tuple[str, ...],
        new: str,
        worker: str | None = None,
        **fields: Any,
    ) -> bool:
        """UPDATE ... WHERE status = expected (and owner); True only if exactly one row moved.

        One fixed statement: each optional field is set only when its flag is true, so no SQL is
        ever built from strings."""
        expected = (expected,) if isinstance(expected, str) else expected
        unknown = set(fields) - {"state", "record", "worker_id", "lease_until"}
        if unknown:
            raise ValueError(f"unknown job field {', '.join(sorted(unknown))}")
        params = {
            "new": new,
            "job": job,
            "expected": list(expected),
            "worker": worker,
            "set_state": "state" in fields,
            "state": Jsonb(fields.get("state")),
            "set_record": "record" in fields,
            "record": Jsonb(fields.get("record")),
            "set_worker_id": "worker_id" in fields,
            "worker_id": fields.get("worker_id"),
            "set_lease": "lease_until" in fields,
            "lease_until": fields.get("lease_until"),
        }
        cur = self.conn.execute(
            """
            UPDATE jobs SET
                status = %(new)s,
                updated_at = now(),
                state = CASE WHEN %(set_state)s THEN %(state)s ELSE state END,
                record = CASE WHEN %(set_record)s THEN %(record)s ELSE record END,
                worker_id = CASE WHEN %(set_worker_id)s THEN %(worker_id)s::text
                                 ELSE worker_id END,
                lease_until = CASE WHEN %(set_lease)s THEN %(lease_until)s::timestamptz
                                   ELSE lease_until END
            WHERE id = %(job)s AND status = ANY(%(expected)s)
              AND (%(worker)s::text IS NULL OR worker_id = %(worker)s)
            """,
            params,
        )
        if cur.rowcount == 1:
            self.event(job, "state", {"from": list(expected), "to": new})
            return True
        return False

    def checkpoint(self, job: str, worker: str, state: dict) -> None:
        """Save the run's progress before the next step (resume point after a crash)."""
        cur = self.conn.execute(
            "UPDATE jobs SET state = %s, updated_at = now()"
            " WHERE id = %s AND worker_id = %s AND status = 'running'",
            (Jsonb(state), job, worker),
        )
        if cur.rowcount != 1:
            raise LostLease(f"{worker} no longer holds {job}")

    def set_cim(
        self, job: str, worker: str, version: str | None, definitions: dict[str, str]
    ) -> None:
        """The CIM version and definition hash per model the job's CIM stage used (by its
        worker only)."""
        self.conn.execute(
            "UPDATE jobs SET cim_version = %s, cim_definitions = %s"
            " WHERE id = %s AND worker_id = %s",
            (version, Jsonb(definitions), job, worker),
        )

    # --- reads -------------------------------------------------------------------------

    def get(self, job: str) -> dict | None:
        return self.conn.execute("SELECT * FROM jobs WHERE id = %s", (job,)).fetchone()

    def jobs(self, limit: int = 100) -> list[dict]:
        return self.conn.execute(
            "SELECT id, status, source_key, form, tokens, cost_usd, created_at, updated_at"
            " FROM jobs ORDER BY created_at DESC LIMIT %s",
            (limit,),
        ).fetchall()

    # --- ledger ------------------------------------------------------------------------

    def event(self, job: str, event: str, data: dict | None = None) -> None:
        """Append a ledger row; its id, prev_hash and hash are set by the chain trigger."""
        if not job:
            raise ValueError("a ledger event needs its job (platform events: platform_event)")
        self.conn.execute(
            "INSERT INTO ledger (job_id, event, data) VALUES (%s, %s, %s)",
            (job, event, Jsonb(data or {})),
        )

    def platform_event(self, event: str, data: dict) -> None:
        """A ledger row that belongs to no job (for example a CIM install on a sandbox), in the
        same hash chain. Only PLATFORM_EVENTS (the database checks the same list)."""
        if event not in PLATFORM_EVENTS:
            raise ValueError(f"{event} is not a platform event")
        self.conn.execute(
            "INSERT INTO ledger (job_id, event, data) VALUES (NULL, %s, %s)", (event, Jsonb(data))
        )

    def events(self, job: str, after: int = 0, limit: int = 500) -> list[dict]:
        return self.conn.execute(
            "SELECT id, at, event, data FROM ledger WHERE job_id = %s AND id > %s"
            " ORDER BY id LIMIT %s",
            (job, after, limit),
        ).fetchall()

    # --- budgets and switches -----------------------------------------------------------

    def add_tokens(self, job: str, n: int) -> None:
        with self.conn.transaction():
            self.conn.execute("UPDATE jobs SET tokens = tokens + %s WHERE id = %s", (n, job))
            self.conn.execute(
                "INSERT INTO usage (day, tokens) VALUES (%s, %s)"
                " ON CONFLICT (day) DO UPDATE SET tokens = usage.tokens + EXCLUDED.tokens",
                (datetime.now(UTC).date(), n),
            )

    def add_cost(self, job: str, usd: float) -> None:
        """A model call's cost (USD), on the job and on the day across every provider."""
        if usd <= 0:
            return
        with self.conn.transaction():
            self.conn.execute("UPDATE jobs SET cost_usd = cost_usd + %s WHERE id = %s", (usd, job))
            self.conn.execute(
                "INSERT INTO usage (day, cost_usd) VALUES (%s, %s)"
                " ON CONFLICT (day) DO UPDATE SET cost_usd = usage.cost_usd + EXCLUDED.cost_usd",
                (datetime.now(UTC).date(), usd),
            )

    def add_day_usage(self, tokens: int, usd: float) -> None:
        """Model use outside any job (a provider test): the day's budgets only."""
        self.conn.execute(
            "INSERT INTO usage (day, tokens, cost_usd) VALUES (%s, %s, %s)"
            " ON CONFLICT (day) DO UPDATE SET tokens = usage.tokens + EXCLUDED.tokens,"
            " cost_usd = usage.cost_usd + EXCLUDED.cost_usd",
            (datetime.now(UTC).date(), tokens, usd),
        )

    def cost_today(self) -> float:
        row = self.conn.execute(
            "SELECT cost_usd FROM usage WHERE day = %s", (datetime.now(UTC).date(),)
        ).fetchone()
        return float(row["cost_usd"]) if row else 0.0

    def budget_hits(self, days: int = 7) -> int:
        """Runs stopped by a budget in the last `days` (ledger log events of kind budget)."""
        return self.conn.execute(
            "SELECT count(*) AS n FROM ledger WHERE event = 'log' AND data->>'kind' = 'budget'"
            " AND at > now() - make_interval(days => %s)",
            (days,),
        ).fetchone()["n"]

    def tokens_today(self) -> int:
        row = self.conn.execute(
            "SELECT tokens FROM usage WHERE day = %s", (datetime.now(UTC).date(),)
        ).fetchone()
        return int(row["tokens"]) if row else 0

    def kill_switch(self) -> bool:
        row = self.conn.execute("SELECT value FROM settings WHERE key = 'kill_switch'").fetchone()
        return bool(row and row["value"] is True)

    def set_kill_switch(self, on: bool) -> None:
        self.conn.execute(
            "UPDATE settings SET value = %s WHERE key = 'kill_switch'", (Jsonb(bool(on)),)
        )

    # --- TA registry (migration 003) ---------------------------------------------------

    def ta(self, app: str) -> dict | None:
        return self.conn.execute("SELECT * FROM tas WHERE app = %s", (app,)).fetchone()

    def tas(self) -> list[dict]:
        return self.conn.execute(
            "SELECT t.*, (SELECT json_agg(v.version ORDER BY v.created_at) FROM ta_versions v"
            " WHERE v.app = t.app) AS versions FROM tas t ORDER BY t.app"
        ).fetchall()

    def ta_versions(self, app: str) -> list[dict]:
        """Every version, oldest first, with the job that built it (its samples and profile)
        and the 17b metadata (NULL for versions registered before it)."""
        return self.conn.execute(
            "SELECT v.version, v.job_id, v.sha256, v.created_at, v.parent_version,"
            " v.test_sha256, v.changelog, v.approved_by, j.sample_path,"
            " j.content_sha256, j.form->>'manifest_sha256' AS manifest_sha256,"
            " j.form->>'validation' AS validation, j.record->>'sha256_test' AS job_sha256_test,"
            " j.record->'masked_regression' AS masked_regression,"
            " j.state->'profile' AS profile FROM ta_versions v JOIN jobs j ON j.id = v.job_id"
            " WHERE v.app = %s ORDER BY v.created_at, v.version",
            (app,),
        ).fetchall()

    def register_ta(self, record: dict, version: str, sha256: str, **meta: Any) -> None:
        """A newly promoted TA and its first version. meta: parent_version, test_sha256,
        changelog, approved_by (written once, at insert)."""
        with self.conn.transaction():
            self.conn.execute(
                "INSERT INTO tas (app, sourcetype, vendor, product, owner_job, current_version)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    record["app"],
                    record["sourcetype"],
                    record["vendor"],
                    record["product"],
                    record["job"],
                    version,
                ),
            )
            self._insert_version(record["app"], version, record["job"], sha256, meta)
            self.ta_event(record["app"], "registered", {"version": version, "job": record["job"]})

    def add_version(
        self, app: str, previous: str, version: str, job: str, sha256: str, **meta: Any
    ) -> None:
        """An update's new version; refused unless the registry is still at `previous`."""
        with self.conn.transaction():
            self._insert_version(app, version, job, sha256, meta)
            self.set_current_version(app, previous, version, "updated", {"job": job})

    def _insert_version(self, app: str, version: str, job: str, sha256: str, meta: dict) -> None:
        unknown = set(meta) - {"parent_version", "test_sha256", "changelog", "approved_by"}
        if unknown:
            raise ValueError(f"unknown version field {', '.join(sorted(unknown))}")
        changelog = meta.get("changelog")
        self.conn.execute(
            "INSERT INTO ta_versions (app, version, job_id, sha256, parent_version, test_sha256,"
            " changelog, approved_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                app,
                version,
                job,
                sha256,
                meta.get("parent_version"),
                meta.get("test_sha256"),
                Jsonb(changelog) if changelog is not None else None,
                meta.get("approved_by"),
            ),
        )

    def add_artifact(self, app: str, version: str, kind: str, sha256: str, size: int) -> bool:
        """Record a stored package of a version (insert-only). False if that kind is already
        recorded with the same hash (a replay); a different hash is refused."""
        with self.conn.transaction():
            cur = self.conn.execute(
                "INSERT INTO ta_artifacts (app, version, kind, sha256, size)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (app, version, kind, sha256, size),
            )
            if cur.rowcount == 1:
                self.ta_event(app, "stored", {"version": version, "kind": kind, "sha256": sha256})
                return True
        row = self.artifact(app, version, kind)
        if row is None or row["sha256"] != sha256:
            raise RuntimeError(f"{app} {version} already has a different {kind} package")
        return False

    def artifact(self, app: str, version: str, kind: str) -> dict | None:
        return self.conn.execute(
            "SELECT * FROM ta_artifacts WHERE app = %s AND version = %s AND kind = %s",
            (app, version, kind),
        ).fetchone()

    def artifacts(self, app: str, version: str | None = None) -> list[dict]:
        return self.conn.execute(
            "SELECT * FROM ta_artifacts WHERE app = %s AND (%s::text IS NULL OR version = %s)"
            " ORDER BY version, kind",
            (app, version, version),
        ).fetchall()

    def ta_events(
        self, app: str, kinds: tuple[str, ...] | None = None, limit: int = 500
    ) -> list[dict]:
        """A TA's registry history, newest first (only `kinds`, when given)."""
        return self.conn.execute(
            "SELECT id, at, event, data FROM ta_events WHERE app = %s"
            " AND (%s::text[] IS NULL OR event = ANY(%s)) ORDER BY id DESC LIMIT %s",
            (app, list(kinds) if kinds else None, list(kinds) if kinds else None, limit),
        ).fetchall()

    def deprecations(self, app: str) -> dict[str, dict]:
        """Versions deprecated now (their latest deprecated/undeprecated event is deprecated):
        {version: {"reason", "by", "at"}}. Deprecation is history, never a version change."""
        out: dict[str, dict] = {}
        seen: set[str] = set()
        for e in self.ta_events(app, ("deprecated", "undeprecated"), limit=100_000):
            v = e["data"].get("version")
            if v in seen:
                continue
            seen.add(v)
            if e["event"] == "deprecated":
                out[v] = {
                    "reason": e["data"].get("reason"),
                    "by": e["data"].get("by"),
                    "at": e["at"],
                }
        return out

    def deprecation(self, app: str, version: str) -> dict | None:
        return self.deprecations(app).get(version)

    def set_current_version(
        self, app: str, previous: str, version: str, event: str, data: dict | None = None
    ) -> None:
        cur = self.conn.execute(
            "UPDATE tas SET current_version = %s, updated_at = now()"
            " WHERE app = %s AND current_version = %s",
            (version, app, previous),
        )
        if cur.rowcount != 1:
            raise RuntimeError(f"{app} is no longer at version {previous}")
        self.ta_event(app, event, {"from": previous, "to": version, **(data or {})})

    def ta_event(self, app: str, event: str, data: dict | None = None) -> None:
        self.conn.execute(
            "INSERT INTO ta_events (app, event, data) VALUES (%s, %s, %s)",
            (app, event, Jsonb(data or {})),
        )

    # --- cluster-wide locks -------------------------------------------------------------

    @contextmanager
    def advisory(self, key: int) -> Iterator[None]:
        self.conn.execute("SELECT pg_advisory_lock(%s)", (key,))
        try:
            yield
        finally:
            self.conn.execute("SELECT pg_advisory_unlock(%s)", (key,))

    @contextmanager
    def ta_lock(self, app: str) -> Iterator[None]:
        """One promotion or rollback of a TA at a time, across every process (appsec M2)."""
        self.conn.execute("SELECT pg_advisory_lock(hashtext(%s))", (f"ta:{app}",))
        try:
            yield
        finally:
            self.conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (f"ta:{app}",))

    @contextmanager
    def llm_slot(
        self, slots: int, provider: str | None = None, concurrency: int = 1
    ) -> Iterator[None]:
        """One of `slots` model-call slots across every worker process and, with `provider`,
        one of that provider's `concurrency` slots too. All or nothing: a caller waiting for
        one pool holds no slot of the other."""
        pools = [
            [
                ("SELECT pg_try_advisory_lock(%s) AS ok", k, "SELECT pg_advisory_unlock(%s)")
                for k in range(LLM_SLOT_BASE, LLM_SLOT_BASE + slots)
            ]
        ]
        if provider is not None:
            pools.append(
                [
                    (
                        "SELECT pg_try_advisory_lock(hashtext(%s)) AS ok",
                        f"llm:{provider}:{k}",
                        "SELECT pg_advisory_unlock(hashtext(%s))",
                    )
                    for k in range(concurrency)
                ]
            )
        while True:
            held = []
            for pool in pools:
                got = next(
                    (s for s in pool if self.conn.execute(s[0], (s[1],)).fetchone()["ok"]), None
                )
                if got is None:
                    break
                held.append(got)
            if len(held) == len(pools):
                try:
                    yield
                finally:
                    for _, key, unlock in held:
                        self.conn.execute(unlock, (key,))
                return
            for _, key, unlock in held:
                self.conn.execute(unlock, (key,))
            self.conn.execute("SELECT pg_sleep(0.5)")
