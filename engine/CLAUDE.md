# engine/ conventions (Python)

Root rules in [../CLAUDE.md](../CLAUDE.md) apply. Design: [../docs/design.md](../docs/design.md). Rules marked "planned" are the rule to follow when that part lands; until then the current behaviour is described next to them.

## Language and tooling
- Python 3.12. Type hints on every public function.
- Ruff for lint and format (config in `pyproject.toml`, line length 100). Run `make lint`.
- pytest for tests in `engine/tests/`, mirroring the package layout (`tests/guardrails/test_*.py`).
- Plain Python, no agent framework (design decision). A new library needs a line in the design doc's tech stack table with the reason.

## Structure
- One package: `parsemaxxing`. Built modules: `api`, `orchestrator`, `agents`, `tools`, `guardrails`, `validator`, `ta_builder`, `ledger`, `cim_spec`, `generator`, `settings`, `secrets`, `auth` (local accounts and LDAP), `llm` (provider adapters, Phase 16), `environments` (customers, environments, nodes, credentials, connection tests, discovery, versions, tenant helper, Phase 17); bootstrap is `config.py`. Planned: `deploy`, `discovery`, `drift`, `routing`, `knowledge`, `masking`, `analytics`, `ta_store`.
- Pydantic models for every agent output, tool-call argument, API body and config object. Validate at the boundary; inside, trust the types.
- Never hardcode URLs, model names, tokens or passwords.

## Settings and secrets
- Bootstrap: `config.py` is the only module that reads `os.environ` (`tests/test_bootstrap.py` scans every module's AST; the `tools/probes/` lab scripts are exempt). Bootstrap values: the PostgreSQL connection (`POSTGRES_*`; `POSTGRES_PASSWORD_FILE` / `POSTGRES_APP_PASSWORD_FILE` win, both set and different is refused; `DATABASE_URL`, `MIGRATE_DATABASE_URL`), `PARSEMAXXING_KEK_FILE`, `PARSEMAXXING_PACKAGES_DIR`, `PARSEMAXXING_RUNS_DIR`, `WEB_ORIGINS` (comma list; `WEB_ORIGIN` as fallback), `ALLOWED_HOSTS`, `PARSEMAXXING_TRUSTED_PROXIES`, `PARSEMAXXING_LOG_LEVEL`, `PARSEMAXXING_BACKUPS_DIR` (backup default and Security health), `PARSEMAXXING_GIT_COMMIT` (baked at image build, shown in About), and for the CLI `PARSEMAXXING_API_URL` and `PARSEMAXXING_API_TOKEN` (`config.api_url()` / `config.api_token()`; the token is never read from `.env`). Other code calls `config` functions or reads `config.Settings`.
- Settings: runtime settings only through `SettingsService(conn, config.environ()).get(Group, scope)` (scope always explicit); the engine's `config.Settings` is built from the groups by `config.runtime()`. A variable named by a field (`setting(env=...)`) overrides it read-only. A new tunable is a field of a group in `settings/groups.py`, not a module constant.
- Secrets: only through the vault, `with vault.use(secret_id, scope) as p: p.text()` (sync), or `with settings.secrets.use(name) as value:` in engine code. Decrypted only inside that block (a long-lived client built from it, an LLM SDK client or a splunk `Service`, keeps the token in memory for the process lifetime), never returned by the API, never in `repr`, exceptions, logs, the ledger or prompts. A secret's variable (`LLM_API_KEY`, `SPLUNK_SEARCH_TOKEN`, `SPLUNK_DEPLOY_TOKEN`), when set and non-empty, is a read-only override that wins over the vault, as for plain settings; otherwise the vault value is used (`parsemaxxing settings import-env` moves v1 values into the vault).

## API
- Built (Phase 12): errors use the one error envelope `{"error": {"code", "message", "request_id"}}` (plus `detail` for the v1 web UI) and every response has `X-Request-ID`; `HTTPException` messages are written for the client, never internals; unexpected errors return "internal error" and are logged with the request id.
- Built (Phase 13): every route declares its role through `auth/policy.py` (`Viewer` / `Admin` annotated parameters, i.e. `Depends(require(Role.X))`) or is listed in `policy.PUBLIC`; `create_app` refuses to build with a route that has neither, and `tests/auth/test_auth.py` checks every route as anonymous, viewer and admin. Security events go to `auth_events` (`auth/events.py`). See [parsemaxxing/auth/CLAUDE.md](parsemaxxing/auth/CLAUDE.md).
- Built (Phase 15): settings over HTTP only through `api/settings_api.py` (secret fields write-only into the vault; groups with their own routes, today `ldap`, are refused there); a route that must not count as session activity uses `touch=False` (`Peek`), and any GET with `X-Pmx-Background: 1` is not activity; settings writes, import, export, the connection tests and other security-relevant admin actions use `AdminSession` (no API tokens).
- Object-level checks on every id in a path (environment, customer, job, deployment, TA): validate the shape, check it exists (404) before acting; another user's object looks missing.

## Safety conventions
- SQL: parameterized queries only; state transitions as `UPDATE ... WHERE status = '<expected>'` and check the row count.
- Migrations: numbered SQL files in `ledger/migrations/` (`NNN_name.sql`, next free number), at most one per phase; never edit a merged one.
- Subprocess: argument lists, never `shell=True`.
- Paths: resolve and verify they stay inside the allowed root; never follow symlinks at intake.
- `.conf` files: only through the one escaping writer in `ta_builder`.
- Splunk: only through `tools` (search guard, scoped tokens); ingest targets must start with `pmx_`. Test deploys go only to sandboxes.
- Production Splunk (Phase 18, planned): written only from `deploy/`, and only with an approval naming the package SHA-256, environment and tiers.
- Customer searches: built only with `environments/tenant.py` `tenant_search` (code-owned base search on one allowlisted index, pipeline through `tools/search_guard.py`); no production search exists yet (Phases 18 and 21). Allowlists never name or match a shared index (`tenant.SHARED`).
- Environments (Phase 17): every node or credential lookup takes its environment (another environment's id is a 404); a credential's vault scope comes from its own node (`store.node_scope`), never from the request. Admin-supplied management URLs pass `environments/net.check_url` before any connection; node calls never follow redirects, verify TLS by default and have a 30 s overall deadline. Only the sandbox `lab` runs jobs until the worker builds a Splunk client per sandbox (`store.SANDBOX_ONLY`). A job's egress scopes come from `store.job_scopes` (its sandbox and every environment of its customer); a job without a customer counts every stored scope.
- Outbound fetches to admin-supplied URLs (planned, Phase 20): only through the SSRF-safe fetch helper; TLS verification on by default.
- LLM providers (built, Phase 16): one adapter per provider kind in `llm/` (`openai` SDK for OpenAI-compatible and Azure, `anthropic` SDK for Anthropic); agents call `LLMClient.structured(..., agent=...)` and never know the provider; no provider name in code identifiers or prompts (presets are data). SDK clients get every value explicitly (never their environment variables), never follow redirects, and a `hosted` provider needs https. The registry and assignments live in `orchestrator/providers.py` (migration 010); a provider key is a vault secret, never a column. Every message passes `_outgoing` in the LLM client, the one choke point: it refuses a hosted provider the data policy forbids (fail closed) and is where masking plugs in (Phase 21, planned; until then data passes unchanged, so `data_policy.hosted_models_allowed` defaults to false). Egress is checked at upload, at claim and before each call; a fallback is used only on infrastructure errors, never for bad output, and only if egress allows it. Each call is one `llm_call` ledger event (agent, provider, model, mode, tokens, cost, latency, outcome; never prompt or reply).
- Timeouts on every Splunk and model call.
- Logging: never log secrets, tokens or full prompts containing credentials; redact before writing to the ledger.
- Ledger: rows only through `Store.event`; the hash chain is computed by the migration 006 trigger; `parsemaxxing ledger verify` checks it.
- Untrusted text (logs, form fields, search results, retrieved knowledge) is passed to models as delimited data, never concatenated into instructions.
- Add-on versions are never deleted or rewritten; real logs are purged within 30 days of job end (design 7.15, 7.19).

## Tests
- Every new branch of logic has a test. Every guardrail has an adversarial test that tries to bypass it.
- Tests use only synthetic data from `parsemaxxing/generator/fixtures/`. Tests on `samples-local/` data are marked `local_only` and skipped in CI.
- Tests that need a real OpenLDAP container are marked `ldap_integration` (docker; skipped without it, required in CI with `PARSEMAXXING_LDAP_IT=1`). See [tests/README.md](tests/README.md).
