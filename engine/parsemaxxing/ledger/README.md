# ledger

PostgreSQL models for the job queue and the append-only run ledger, written on every state transition.

Status: built: `migrations/` (001 jobs and ledger, 002 final states and the limited app role, 003–004 the TA registry, 005 rename, 006 settings, vault and the ledger hash chain, 007–008 auth and directory users, 009 the app shell: SELECT on `schema_migrations` for the app role and an `auth_events (event, id)` index, 010 LLM providers: `llm_providers` (config, vault key id, last probe, version), `llm_assignments` (one row per agent, foreign keys refuse deleting a provider in use), `cost_usd` on `jobs` and `usage`, an index on budget hits), `store.py` (queue, leases, guarded transitions, append-only ledger with NOTIFY, usage in tokens and US dollars per job and per day, kill switch, global and per-provider LLM slots, advisory locks, `verify_ledger`), `backup.py` (encrypted backups). See [docs/design.md](../../../docs/design.md), section "Concurrency and continuous operation".

## Hash chain (migration 006, section 5)

- Every ledger row has `prev_hash` (the previous row's `hash`, 64 zeros for the first) and `hash` = SHA-256 of the JSON array `[prev_hash, id, job_id, at (UTC, microseconds), event, data]` (SQL function `ledger_row_hash`).
- A `BEFORE INSERT` trigger computes both and assigns the id after a transaction-level advisory lock (7002), so appends are serialised and id order is commit order. Values a caller sends for `id`, `prev_hash` or `hash` are replaced. Existing rows were backfilled in id order.
- Rows are written only through `Store.event` (a test greps for any other `INSERT INTO ledger`).
- `parsemaxxing ledger verify` (exit 5 on a problem) reports rows whose content no longer matches their hash (edited, or moved to another id) and rows whose `prev_hash` does not match the row before (a row removed or moved), even when a superuser bypassed the append-only triggers. It prints the head (id, hash). Anchor: `parsemaxxing ledger head` prints the newest row as `<id>:<hash>`; record it outside the server, and `parsemaxxing ledger verify --expect-head <id>:<hash>` then also fails if that row is gone or changed (a removed tail, or a chain a superuser recomputed from before that row). Rows after the anchor are covered only by the chain until a newer head is recorded.

## Backups (`backup.py`)

- `parsemaxxing backup [--out-dir backups]`: `pg_dump --format=custom` (owner account) piped to `age --encrypt --recipient <backup.age_recipient>`; folder 0700, file `pmx-<UTC>.dump.age` 0600; this tool's backups older than 30 days (and their checksum files) are pruned at each run (design 7.19). Beside each backup, `pmx-<UTC>.dump.age.sha256` (0600) holds the SHA-256 of the encrypted file (`sha256sum` format) and, on a second line, `ledger-head <id>:<hash>` read before the dump started. The recipient is the settings field `backup.age_recipient` (platform), overridable by `PARSEMAXXING_BACKUP_RECIPIENT`.
- `parsemaxxing restore <file> --identity <age key file> --target-dsn <dsn> --yes`: the file is checked against its `.sha256` first (missing, malformed or mismatched: refused, nothing restored), then `age --decrypt` piped to `pg_restore --clean --if-exists --no-owner --single-transaction --exit-on-error`. Roles are cluster-wide and not in the dump: `parsemaxxing_app` must exist on the target cluster (restore on the same cluster, or run `parsemaxxing migrate` on an empty database there first). After the restore the ledger chain of the target is verified with the recorded head as anchor; a failure is reported (the data is already restored).
- The database password reaches `pg_dump`/`pg_restore` only as `PGPASSWORD`, never on a command line; nothing logs it or the identity. Child processes get only `PATH`, `HOME`, `LANG` and (pg_dump/pg_restore only) `PG*` variables. The add-on package store (design 7.15) is not in the backup yet (planned).

## Model calls (Phase 16)

- Every model call is one `llm_call` ledger event: agent, provider, model, structured-output mode, input and output tokens, cost in US dollars (from the registry prices), latency and outcome (failed calls too). The prompt and the reply are never stored.
- Its cost is added to `jobs.cost_usd` and to the day's `usage.cost_usd`; the daily cost cap reads that sum across every provider. A resumed job starts from the tokens and cost it already spent, so the run caps hold across crashes and reviews.
