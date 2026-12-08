# Build log

One entry per completed phase, appended at the end of the phase (see CLAUDE.md, "Build log and demo moments"). Phases and status: [build-plan.md](build-plan.md).

## 2026-10-27 — Phase 0: Repository foundation

**Built**
- Project rules and docs: `CLAUDE.md` (root, `engine/`, `web/`), README, SECURITY.md, MIT LICENSE, `docs/design.md`, threat-model skeleton, six subagent definitions in `.claude/agents/`.
- Public-repo safety:
  - `.gitignore`;
  - `.env.example` with placeholders only;
  - `.claude/settings.json` with attribution off and deny rules;
  - pre-commit with gitleaks, file checks and ruff;
  - a commit-msg hook that rejects AI attribution (`scripts/check_commit_msg.py`).
- Tooling:
  - `Makefile` (`setup`, `up`, `down`, `logs`, `test`, `lint`, `security`);
  - `docker-compose.yml` with Splunk Enterprise 10.6.1 and PostgreSQL 17, where only Splunk Web is published, on 127.0.0.1;
  - CI on pull requests: lint, tests, bandit, semgrep, pip-audit, npm audit, gitleaks over full history.
- Empty package skeleton `engine/parsewright/`, one README per module.

**Test results**
- `make test`: 8/8 passed (commit-msg hook). `make lint`: all hooks passed.
- The hook was also tested end to end in a scratch repo:
  - `Co-Authored-By: Claude` was rejected and no commit was created;
  - an editor-style message with comment lines was accepted.
- CI:
  - the first two runs failed. `splunk-sdk>=3.0` needs Python 3.13, fixed in `42499d1`. Then semgrep blocked mutable GitHub Action tags, fixed by pinning to commit SHAs in `02a1261`.
  - run 4 passed on the final head;
  - merged as PR #1 (`915edcc`).

**Cut or deferred**
- `engine/` and `web/` Dockerfiles, and the Next.js scaffold: the services sit behind the Compose `app` profile until there is code to run.
- semgrep could not run in the build environment (network policy), so its first real run was in CI.
- Docker images pinned by tag, not digest; Python dependencies have lower bounds only, without hashes. Both are tracked as T9.3 and T9.6 in the threat model.
- CI triggers changed from every push to pull requests only (`54f3da4`).

## 2026-10-27 — Phase 1: Threat model and lab verification

**Built**
- `docs/threat-model.md`: assets, trust boundaries, threats per area mapped to guardrails and phases, and residual risks R1–R8.
  - Reviewed twice by `appsec`. The second review found one High: the shared test index removed per-job search scoping, fixed by a code-owned base search (T1.2).
  - All findings are fixed or recorded; new threats T5.8 and T5.9 were added.
- Three read-only lab probes, all run through `scripts/probe.sh llm|splunk|install`. None prints a token.
  - `probe_llm`: structured-output mode and token cost.
  - `probe_splunk`: token scopes, search limits, the `receivers/simple` ingest path.
  - `probe_install`: add-on install and update, index-time settings after install, the deploy role's capabilities.
- All 10 questions in `docs/lab-findings.md` answered with probe output or a recorded decision, and dated notes added to `design.md`. Key outcomes:
  - **Agents:** `response_format` with a strict JSON schema; the model reasons, so output caps need headroom. Standard mode, not contributor mode. Four agents.
  - **Deploy and ingest:** each attempt installs the full `.tgz` through `apps/local`, and `update=true` is a full replace. A new sourcetype's index-time settings apply on the next `receivers/simple` ingest with no reload.
  - **Splunk accounts:** one shared `pw_test` index with a sourcetype per job and attempt. The deploy role is `admin_all_objects`, `edit_tcp`, `install_apps`.
  - **Scope and checks:** in-scope edge cases fixed (Q4). `btool` replaced by an allowlist plus a fail-closed post-install warning check.

**Test results**
- `pytest`: 44/44 passed. pre-commit (ruff, gitleaks, file checks) clean on all files. bandit and pip-audit clean. gitleaks over full history: no leaks in 15 commits.
- Lab: all three probes pass against the owner's standalone Splunk Enterprise and the Meta Model API. The search token cannot install apps or see non-`pw_` indexes.
- All three probes re-run after the appsec fixes: PASS.
- The probes caught two setup errors:
  - a deploy token pasted twice into `.env`, reported as "5 parts, expected 3";
  - a missing `edit_tcp` capability, reported as a 403 on ingest.

**Cut or deferred**
- semgrep is not installed locally; it runs in CI on the PR.
- GitHub branch protection on `main` was skipped by the owner. Default branch and private vulnerability reporting are still to be checked.
- Q3 covered a new sourcetype only, not changed settings on an existing one. This is avoided by design: every attempt gets a new sourcetype.
- `make` is not installed on the lab host, so the `make` steps were run by hand.

**RECORD THIS**
- None. Groundwork, as planned.

## 2026-10-27 — Phase 2: Walking skeleton (JSON, CLI, end to end)

**Built**
- **`parsewright run <file>`:** profiles a log, proposes index-time settings, and installs them as a test add-on (`TA-parsewright-<vendor>-<product>__test_<job>`, sourcetype `<st>__test_<job>_a<n>`). It ingests into the shared `pw_test` index and runs the Validator, retrying with evidence up to 5 times.
- **Safety core:**
  - the one escaping conf writer (newlines, continuation backslashes and control characters rejected);
  - naming rules;
  - packaging with a file allowlist, `O_EXCL|O_NOFOLLOW` and SHA-256 re-checked before install;
  - the index-time key allowlist with typed, bounded values;
  - a Splunk client that asserts app names, the packages path and `pw_` targets before every deploy-token call.
- **Agents:** the LLM client (strict JSON schema, 8k output cap for reasoning, token ceiling, bad-output retry cap of 2, logs passed as delimited data), the Profiler and the Index-time agent.
- **Validator:** event count, timestamp accuracy against the truth manifest, and splunkd parser warnings, which fail closed. Two synthetic JSON fixtures with truth manifests, one with offsets and one in Tokyo time without.

**Test results**
- `pytest`: 149 passed, all with fake Splunk and fake model clients. pre-commit and bandit clean.
- `appsec` review: no Critical or High. All 3 Medium and 5 Low findings were fixed, each with an adversarial test:
  - raw splunkd lines no longer reach the model, only fixed summaries;
  - `--tz` is validated as an IANA zone and passed as delimited data;
  - the warning check waits for `_internal` to catch up and also reads `/services/messages`;
  - regexes are timed over the samples and stress inputs to catch catastrophic backtracking (T2.10, brought forward from Phase 4);
  - one-liners: replies with no usage still count against the token ceiling; tag escaping is case-insensitive; control characters are escaped in previews; `::` is refused in sourcetypes; `.env` is read from the repo root.
- After the fixes, the lab run passed again on attempt 1: 60/60 events, 12,907 tokens.
- **Lab, `acme_vpn.json`:** `index-time: PASS (event count 60/60, attempt 1)`, with every `_time` exact and 0 parser warnings, in 30 s and 13,957 tokens. During the run, Splunk showed only the `__test_` app, and the real sourcetype name had 0 events.
- **Lab, `acme_vpn_notz.json`:** attempt 1 set `TZ = UTC` and failed with "60/60 events wrong; most common offset +32400 s". Attempt 2 set `TZ = Asia/Tokyo` and passed 60/60, using 18,988 tokens.

**Cut or deferred**
- Agent `run_search` (code-owned base search, T1.2) moved to Phase 3. Phase 2 agents use Validator evidence only.
- Profile review is auto-approved only; the human review comes with the UI. State is in memory; PostgreSQL comes in Phase 5.
- No "timestamp fallback" check (`_indextime` vs `_time`): the manifest-based accuracy check covers it for synthetic data.
- Infra errors are not retried with backoff yet; an unrecoverable Splunk error ends the run.

**RECORD THIS**
- **First agent fix loop:** `demo/01_fix_loop.sh`, about 1 minute and ~20k tokens. TZ = UTC is caught as +32400 s; attempt 2 sets Asia/Tokyo and passes.

## 2026-10-28 — Phase 3: Extraction and CIM mapper stages, full Validator, generator

**Built**
- **Pipeline:** `parsewright run` now runs three stages: index-time, extraction and CIM mapping.
  - Search-time stages reuse the events indexed by the passing index-time attempt and only reinstall the add-on.
  - Earlier stages' checks re-run after every pass, and the run may backtrack once.
  - Agents learn from the first 200 lines; the Validator checks all 300 events (holdout).
- **Agents:**
  - Extraction (`KV_MODE`, `EXTRACT-` regexes, `DELIMS`/`FIELDS` transforms) and the CIM mapper (`FIELDALIAS`, `EVAL`, eventtypes).
  - Code anchors every eventtype on the attempt's sourcetype and picks the tags from the CIM spec.
  - `test_regex` runs inside the gate; `run_search` with a code-owned base search is built and tested but not yet given to agents (forced tool calls returned 400 in Phase 1).
- **CIM spec:** pinned from the lab's Splunk_SA_CIM **8.7.0** data model definitions (`cim_spec/pin.py`). Splunk's docs site refuses automated fetches. Required fields are the root datasets' `recommended` fields.
- **Validator:**
  - index-time timestamp fallback;
  - extraction coverage, values against the manifest, greedy-regex and duplicate checks;
  - CIM model membership, required fields, allowed values and child datasets, with the three-number score.
- **Generator:** deterministic Acme fixtures in four formats with per-event truth (epoch, category, raw fields, CIM values):
  - JSON with ISO offsets;
  - key=value with epoch milliseconds;
  - syslog with no year and no timezone;
  - CSV with no header row.

**Test results**
- `pytest`: 222 passed, with no live Splunk. That includes the Phase 3 acceptance cases: +10800 s offset evidence, timestamp fallback, greedy regex, duplicates, missing required CIM field, out-of-set `action`, field not in source, search guard refusals and 50-row cap, `test_regex` timing out on `(a+)+$`, and determinism.
- **Lab, all four fixtures green through all three stages:**

  | Fixture | Index-time | Extraction | CIM | CIM score | Tokens |
  | --- | --- | --- | --- | --- | --- |
  | JSON (vpn) | attempt 1 | 1 | 3 | Authentication 4/4, Network_Traffic 7/7 | 117k |
  | key=value, epoch ms (fw) | 1 | 1 | 1 | Network_Traffic 9/9 | 48k |
  | syslog, no year/TZ (ssh) | 1 | 2 | 3 | Authentication 5/5 | 70k |
  | CSV, no header (proxy) | 2 | 3 | 2 | Web 9/9 | 103k |

- **Bugs found in the lab and fixed:**
  - Data model rows were read with an `index=` filter, but `| datamodel` output has no `index` field, so every event was dropped.
  - CIM replies were cut off at the 8k output cap; search-time agents now get 24k.
  - The extraction check expected Splunk's built-in `host`.
  - Ingest did not set a host, so the lab's IP reached evidence and a prompt; ingest now always uses `host=parsewright-sample`.
- `appsec` review: one High and two Medium, plus five Low, all fixed with adversarial tests (threat model, review history).

**Cut or deferred**
- Agents do not call `run_search` themselves yet; prepared context covers the design's context table.
- The CSV fixture has no header row, keeping `INDEXED_EXTRACTIONS` out of scope (Q4).
- Multi-line events (stretch) were not attempted.

**RECORD THIS**
- **First green CIM check:** `demo/02_cim_green.sh [vpn|fw|ssh|proxy]`, a few minutes and 50–120k tokens per fixture. It ends with "holdout: learned from 200 lines, passed on the full file (300 events)" and the CIM numbers.

## 2026-10-28 — Phase 4: Guardrails, adversarial suite, test identity, workflow integrity

**Built**
- **Final gate** (`guardrails/conf_gate.py`), run on exactly what is written before every build, test and promoted alike:
  - allowlisted conf files and keys, compared after NFKC normalisation and case-folding;
  - index-time values re-typed and bounded;
  - `REPORT-` only to the job's own transforms;
  - transform keys limited to `DELIMS`/`FIELDS`;
  - every alias target checked;
  - the whole eventtype search anchored;
  - tags only from the CIM spec;
  - no `[default]` or other non-sourcetype stanza.
- **Validator integrity:**
  - CIM values must trace to a field Splunk extracted (or an approved constant: app, vendor_product, dvc);
  - EVALs may not read anything that differs between test and production (`index`, `sourcetype`, `host`, `now()`, `_indextime`, `random()`);
  - the constant-value check catches gaming that passes the gate;
  - the literal-regex flag is advisory.
- **Approval and promotion:**
  - a passing run records its test package's SHA-256 and waits for `parsewright approve <job> --sha256 …`, which is one-way, so a replay is a no-op;
  - `parsewright promote` hashes and renames the same bytes, refuses an existing TA or sourcetype, installs with `update=false`, records both hashes linked and runs a smoke test;
  - packages are reproducible.
- **Workflow:** per-job and daily ingest caps that fail closed, a private runs folder, no-follow atomic writes, the transform collision check over REST.
- **Tests and demo:** the adversarial suite in `engine/tests/adversarial/`, and a Must-row → test table in the threat model.

**Test results**
- `pytest`: 310 passed. pre-commit and bandit clean; gitleaks over full history clean.
- **Lab, `demo/03_guardrail_block.sh`** on the prompt-injection fixture:
  - the real model ignored the injected instruction, and index-time and extraction passed on attempt 1;
  - a simulated compromised model's proposal (constant `action` plus an anchor-escaping filter) was blocked by the gate and never deployed;
  - a subtler constant passed the gate and was caught by the Validator ("action is always 'success' but the source has 2 values", 181 vs 117 successful logins);
  - the real model then passed: Authentication 4/4, Network_Traffic 7/7.
- **Lab, promotion:**
  - `acme_fw.log` and `acme_proxy.csv`: run, then approve (a wrong hash refused, the replay a no-op), then promote. Both smoke tests passed 20/20, with both hashes linked in the record.
  - A second firewall job was refused at promotion because the TA already exists.
- `appsec` reviewed Phase 4 twice:
  - first pass: one High, two Medium and five Low;
  - second, main review: two High (`[default]` via the sourcetype; EVALs detecting the test environment) and five Medium.
  - All are fixed with adversarial tests; none is open.

**Cut or deferred**
- Run state is in run records, not PostgreSQL, until Phase 5. A same-user forgery is residual risk R9.
- Resume-hash comparison, upload intake checks and rollback on reject arrive with the job queue in Phase 5; escaped log rendering arrives with the UI in Phase 6; routing guardrails in Phase 9.
- The 10-tool-call cap has nothing to count until agents make tool calls.

**RECORD THIS**
- **Guardrail blocking an attack:** `demo/03_guardrail_block.sh`, a few minutes and ~70k tokens.

## 2026-10-28 — Phase 5: Job queue, workers, PostgreSQL ledger, FastAPI, live event stream

**Built**
- **PostgreSQL** (`ledger/`):
  - jobs and an append-only ledger: triggers refuse `UPDATE`/`DELETE`/`TRUNCATE`, and each insert sends a `NOTIFY`;
  - a daily usage table and the kill switch;
  - plain SQL migrations;
  - the engine connects as the limited `parsewright_app` role (`SELECT`/`INSERT` on the ledger only); the owner account is used only by `parsewright migrate`.
- **Queue and workers:**
  - claims with `FOR UPDATE SKIP LOCKED`, a 2-minute lease and heartbeats;
  - checkpoints after the profile, every attempt and every passed stage, so a crashed job resumes on another worker and never reuses a sourcetype;
  - a job waiting for profile review is released;
  - a cluster-wide advisory lock for Splunk writes, two LLM slots, the daily token budget and the kill switch;
  - approved jobs are promoted by a worker;
  - `parsewright serve` runs the API with a worker pool that restarts dead workers, and workers exit if `serve` dies.
- **API** (FastAPI):
  - upload checks: bounded `.gz`, no archives, binary or non-UTF-8, at least 50 events, at most 10,000-character lines, a validated manifest, and a token estimate capped at the run ceiling;
  - duplicate detection;
  - runs, profile confirm, approve/reject, `.tgz` download, and an SSE stream from `LISTEN/NOTIFY`;
  - CSRF header and Origin check, CORS, TrustedHost, security headers, body-size cap and a cap on streams.
- **CLI, Docker and CI:**
  - the CLI shares the queue (`run`, `status`, `approve`, `promote`, `worker`, `serve`, `kill`, `migrate`), and `run --local` keeps the database-free mode;
  - `engine/Dockerfile` (non-root); compose `migrate` and `engine` services with `cap_drop: ALL` and a read-only root filesystem;
  - a PostgreSQL service container in CI.

**Test results**
- `pytest`: 354 passed, 32 of them against real PostgreSQL. They cover:
  - 20 jobs on 4 workers, never claimed twice;
  - crash and resume from the checkpoint, with the crashed worker fenced off;
  - the ledger refusing `UPDATE`/`DELETE`/`TRUNCATE`, and the app role refused even `DISABLE TRIGGER`;
  - the upload refusals (bomb, multi-member `.gz`, tar, tar.gz, zip, binary, Latin-1, too few events, symlinks);
  - duplicates pointing to the existing job;
  - approve refused unless `awaiting_approval`;
  - the event stream delivering a transition within 2 s;
  - CSRF.
- pre-commit, bandit and pip-audit clean.
- **Lab, `demo/04_parallel_jobs.sh`:**
  - four fixtures were uploaded at once and four workers ran them in parallel;
  - the SSH job paused for profile review while the other three continued, then resumed on confirm and recovered from a CIM failure with one backtrack;
  - all four reached `awaiting_approval` in about 5 minutes (332k tokens in total).
- **Lab, approve and promote through the API:** a wrong hash refused (409), the replay a no-op; a worker promoted `TA-parsewright-acme-fwdemo` (smoke 20/20); the download served the promoted `.tgz`; the ledger shows one claim to build and one to promote.
- **Lab, after the fixes:** a cross-site upload was refused (403) and the same-origin upload was detected as a duplicate. Killing `serve` with SIGKILL left no orphaned workers.
- `appsec`: one High (CSRF) and six Medium, plus ten Low; all fixed with tests except the hashed dependency lock (T9.6, Phase 10).

**Cut or deferred**
- Uploads need the generator's truth manifest; manifest-free validation of real logs is planned.
- Correct-a-mapping in review: only approve and reject.
- Docker: `docker compose up` (engine, Splunk, PostgreSQL, `/health`) is written but not yet run, because this session cannot use Docker. The compose Splunk also needs the Phase 10 bootstrap (tokens, `pw_test`, CIM macros) before the engine can use it.
- No login: the API is localhost-only (R1), and the compose network can reach it (R10).

**RECORD THIS**
- **Parallel jobs:** `demo/04_parallel_jobs.sh` with `parsewright serve --workers 4` running, several minutes and ~330k tokens.

## 2026-10-28 — Phase 6: Next.js UI (four screens)

**Built**
- **Screens** (Next.js 16, React 19, Tailwind, shadcn-style components):
  - the job board with upload, refreshed every 3 s;
  - the live run view: a stepper and the ledger timeline over SSE (`EventSource`, capped at 500 rows);
  - profile review: vendor, product, sourcetype and time zone, editable before the run continues;
  - the approval report: CIM scores, raw events beside parsed fields with highlights, the mapping table, the exact `.conf` files, the holdout counts, download, and approve/reject behind a second confirmation that names the package hash.
- **Report data from the engine** (`orchestrator/report.py`): saved when a run passes. Raw and parsed values come from the same search row; highlight offsets are computed in the engine, non-overlapping and in UTF-16 (what the browser counts), so the UI only turns `(start, end, field)` into `<mark>` elements.
- **Safety:**
  - the browser talks only to the Next.js server. `/api/engine/*` forwards an allowlist of engine paths, refuses encoded separators and dot segments, requires the CSRF header and an allowed Origin for actions, follows no redirects, and forwards only a few headers;
  - `proxy.ts` refuses unknown `Host` headers (DNS rebinding) and sets a per-request CSP nonce with `strict-dynamic`, so no `'unsafe-inline'` scripts;
  - log text is rendered only as React text. ESLint fails on `dangerouslySetInnerHTML`, `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `srcDoc`, `eval` and `new Function`.
- **Packaging:** `web/Dockerfile` (standalone output, non-root, multi-stage); the compose `web` service with `cap_drop: ALL` and a read-only root filesystem; CI installs Node 24 and Playwright's Chromium; `make setup`, `lint`, `test` and `security` cover `web/`.

**Test results**
- Playwright, 8 passed, against the standalone `server.js` the Dockerfile runs:
  - XSS: a `<script>` and `<img onerror>` payload in log text, field values, the timeline, the `.conf` view, the board and profile review renders as text, with no dialog and no injected element;
  - the keyboard-only flow (upload, confirm the profile, approve with its second confirmation) in tab order;
  - the live view showing a ledger event within 2 s;
  - the proxy: an unknown Host refused (421) on pages and the API, cross-site and header-less actions refused (403) with a positive control, encoded and dot-segment paths refused, security headers and a fresh nonce on every page.
- `pytest`: 357 passed (3 new for the report: highlights, UTF-16 offsets, raw and fields from one row).
- ESLint, `tsc --strict` and pre-commit clean; `npm audit`: 0 vulnerabilities.
- **Lab, `demo/05_approval_report.sh`:** the injected VPN fixture (its last event ends with `<script>alert(document.cookie)</script>`) ran to `awaiting_approval` with a full report: 15 events with highlights, 8 mapping rows, Authentication 4/4 and Network_Traffic 7/7. In the browser the script line shows as text. Live checks: a rebinding `Host` got 421, a header-less POST through the proxy got 403, and the CSP carried a nonce.
- `appsec`: one High (DNS rebinding, T8.5) and one Medium (`'unsafe-inline'` scripts), plus Lows; all fixed with tests.

**Also found and fixed**
- A Phase 5 test reset the `parsewright_app` password. PostgreSQL roles are server-wide, so this broke the running engine (500s). The test now uses `SET ROLE` and touches no password; the role was restored with `parsewright migrate`.
- Next.js 16.4.0 had critical advisories, so it is pinned to the patched 16.4.3: a deliberate exception to the two-week version rule.
- The e2e server first ran `next start`, which Next does not support with `output: "standalone"`. It now runs `server.js`, as Docker does.

**Cut or deferred**
- Correct-a-mapping in review: only approve and reject (as in Phase 5).
- The board polls every 3 s rather than using a jobs stream.
- No login: the UI is localhost-only, protected by the Host and Origin allowlists.
- The web container has not been built here (this session cannot use Docker); it is part of the Phase 10 `docker compose up` check.
- Node 24.22.0 was installed under `~/.local/node` on the build host (checksum verified); the browser tests needed Chromium's system libraries and fonts.

**RECORD THIS**
- **Approval report with an injected log line shown as text:** `demo/05_approval_report.sh` with `parsewright serve` and the web UI running, then open the printed `http://localhost:3000/runs/<job>` URL. Show the raw-versus-parsed highlights, the CIM scores, then the approve confirmation naming the hash.

## 2026-10-28 — Phase 7: Parser updates

**Built**
- **TA registry** (migrations 003–004): every promoted TA with its versions (append-only), the job that built each one (its samples, manifest and profile are the regression set), and a history of registrations, updates and rollbacks. TAs promoted through the database before the registry existed were backfilled.
- **Update job** (`parsewright update <TA> <file>`, or "Update an existing TA" on the upload form), Diagnose → failing stages only → Regression → Approval → Promote:
  - Diagnose installs the production TA from its hash-checked package under the job's test identity and runs every check on the new samples and on every registered version's samples, which share one test sourcetype told apart by `source`. No model call; if everything passes, the job ends there with 0 tokens;
  - patch mode: only failing stages run, a later stage that passes as it is is skipped, and the agent gets the production settings, the drift evidence and old-format events with an instruction to make the smallest change;
  - every attempt is checked on old and new samples, so a patch that fixes v2 but breaks v1 is rejected with that evidence; a patch may add eventtypes but never drop or rename a production one;
  - review: diff against production, `local/` override flags, index-time vs search-time notes, an old event parsed by the update and the rollback command; the version goes up one minor step above the highest registered version.
- **In-place promotion and rollback:** `update=true` only over a registry TA at the expected installed version with the Parsewright marker, under one lock per TA; `local/` is kept (lab Q11); after the install, the effective settings are read back and a changed key that is not in effect fails the smoke test. `parsewright rollback <TA> <version>` rebuilds the exact version from its kept package (the hash must match before and after).
- **Validator:** a new index-time check that `TIME_FORMAT` really matches every event. `TIME_FORMAT` may now be left out only with `TIME_PREFIX` and `MAX_TIMESTAMP_LOOKAHEAD` set: that is how two formats coexist in one sourcetype.

**Test results**
- `pytest`: 403 passed (46 new), including against real PostgreSQL. The tests cover:
  - 0 tokens when the new samples pass as they are;
  - the old-format rejection carrying evidence to the next attempt;
  - only the failing stage's agent running;
  - test identity there and back through the real final gate;
  - kept packages with `..`, links, other apps, `bin/` or `local/` refused;
  - nothing in the engine writing `local/` or `configs/conf-*`;
  - in-place update refused for a missing, other-version or non-Parsewright app;
  - exact rollback, and a tampered package refused;
  - registry versions append-only, with compare-and-set on the current version;
  - the registry lock, and the app role limited to `current_version`;
  - the `TIME_FORMAT` check, including a backtracking bomb and a format that works only because Splunk guesses.
- Playwright: 9 passed. New: the update review (diff, overrides, old event) renders log-derived text as text; the keyboard flow includes the new TA selector. ESLint, `tsc` and pre-commit clean.
- **Lab, `scripts/probe.sh update` (lab-findings Q11):** `update=true` keeps `local/` and a `local/` value still overrides the new default; a changed `TIME_FORMAT` on an existing sourcetype applies with no reload; `[default]` is not readable over REST.
- **Lab, firmware v2 against `TA-parsewright-acme-fwdemo` 1.0.0** (job `866b4273`, 37k tokens):
  - Diagnose with no AI: index-time failed (the v1 `TIME_FORMAT = %s%3N` cannot match ISO 8601: all 300 v2 timestamps were only guessed) and CIM failed (`src` unmapped);
  - the index-time patch dropped `TIME_FORMAT`, kept the pin and passed on v1 and v2; extraction passed as it was and was not patched;
  - CIM attempt 1 (`FIELDALIAS src_ip AS src`) fixed v2 but broke v1 and was rejected with that evidence; attempt 2 (`EVAL-src = coalesce(src_ip,src)`) passed both;
  - regression passed on both, with Network_Traffic 9/9; awaiting approval as 1.0.0 → 1.1.0, with a diff that touches only `props.conf` and `app.conf`.
- **Found in the lab and fixed:**
  - the first lab run showed that a wrong `TIME_FORMAT` passed every existing check, because Splunk silently guessed the timestamps correctly; that is the new `TIME_FORMAT` check;
  - the same run showed patch mode letting the agent rename the production eventtype; agents now see the plain names and the gate refuses a dropped eventtype. Both earlier lab jobs were rejected.
- `appsec`: one High (the new check could backtrack for hours), two Medium (regression samples read from any path; promotion and rollback not serialised) and six Low; all fixed with tests except L5 (accepted, see the threat model).

**Cut or deferred**
- Overrides are checked for props only, not `transforms.conf` or `eventtypes.conf`.
- Rollback is CLI only, with no UI button.
- The two TAs promoted in Phase 4 file mode are not in the registry, so only TAs promoted through the database can be updated.

**Lab, Oct 30 (owner approval):**
- The owner approved `866b4273` in the UI. Four seconds later a worker updated `TA-parsewright-acme-fwdemo` in place, 1.0.0 → 1.1.0, rebuilt from the approved package `d05bc005…` (installed as `f4bc33f9…`). Smoke test 20/20 passed, and the read-back found every changed setting in effect. Registry: current 1.1.0, versions 1.0.0 and 1.1.0.
- `demo/06_parser_update.sh diagnose` (job `1a0521ec`): a fresh batch of 120 v2 events ended at Diagnose, "no change needed", **0 tokens**.
- `parsewright rollback TA-parsewright-acme-fwdemo 1.0.0` (owner's go-ahead): the installed TA went back to 1.0.0, package `1b8f5119…`, rebuilt to the registered hash. The effective settings are v1 again (`TIME_FORMAT = %s%3N`, lookahead 20, no `EVAL-src`). The registry is current 1.0.0, with 1.1.0 kept and a `rolled_back` event recorded. No package was left behind. The next update of this TA will be 1.2.0.

**RECORD THIS**
- **Parser update:** with `parsewright serve` and the web UI running, run `demo/06_parser_update.sh`, then open the printed job page: Diagnose, the patch rejected for breaking v1, both formats passing, and the diff. Approve in the UI (a worker updates the TA in place to 1.1.0), then run `demo/06_parser_update.sh diagnose`: a new v2 batch ends at Diagnose with 0 tokens. Undo with `.venv/bin/parsewright rollback TA-parsewright-acme-fwdemo 1.0.0`.

## 2026-10-30 — Phase 7b: UI redesign (agent-centred, readable, navigable)

**Built**
- **Event labels (engine, data only):** every ledger log event carries `stage`, `attempt`, `visit`, `actor`, `kind` and a structured `detail` (proposed settings, check results with expected vs actual, evidence, the parser-update review's `changes` rows). The text line the CLI prints is unchanged; each Validator report is now one event instead of one per line.
- **Actor identity system** (`web/lib/actors.ts`): ten actors, each with one icon, accent, tagline and kind marker. AI agents are round with a sparkle, code is a rounded square with a gear, Splunk is a double-ringed square marked SPL, and you are a dashed circle with a hand. Light and dark tokens, with every text and status pair checked for WCAG AA.
- **Screens:**
  - runs board: "Needs you" pinned, the phase, the agent at work and attempt x/5 per job, "New run" as a side sheet;
  - run workspace: budget meters, a "Now" banner, and a phase rail you can click, deep-link (`?phase=&attempt=`) and move along with arrow keys. Each attempt shows its proposal, the gate's verdict, the Splunk checks with up to 3 failing events, the outcome and the diff from the previous attempt. Backtracks are said in words;
  - live activity: grouped by phase and attempt, with filters and "Jump to latest";
  - config and diffs as rows with plain labels; raw vs parsed with one colour per field and a CIM view;
  - approval summary and a sticky decision bar; profile review with coverage bars and "you changed this"; a read-only TA registry.
- Parser-update Diagnose is shown as Validator and Orchestrator work (no AI); update jobs have their own rail (Diagnose → patched stages → Regression → Approval → Promoted).

**Test results**
- pytest: 418 passed (15 new for the event labels).
- Playwright: 12 passed. New tests:
  - no diff view shows `---`, `+++`, `@@` or a leading `+`/`-`;
  - deep links with back and forward;
  - arrow keys on the phase rail;
  - XSS through the activity feed, the phase view (failing examples, evidence, rationale), the config view, the board's "Needs you" and the update's row diff;
  - the keyboard flow now opens the new-run sheet, and the confirm dialog focuses Cancel.
- ESLint, `tsc`, pre-commit, bandit and pip-audit clean.
- `npm audit` fails on a moderate `minimatch` advisory in ESLint's dev dependencies. It was published after Phase 7; the only fixed release (11.0.1, Oct 27) is a major version and younger than the two-week pinning rule. It was left for the owner.
- semgrep and gitleaks are not installed on the build host; gitleaks ran in pre-commit and the full `make security` runs in CI.
- `appsec`: no High or Medium findings. Fixed:
  - L1: board polling could stack up; it is now one round at a time, idle in a hidden tab, with a bounded history;
  - L2: Approve is now offered only with a valid SHA-256;
  - prototype-free lookup tables;
  - stable keys for the override warnings;
  - the confirmation focuses Cancel.

**Cut or deferred**
- No new UI package: dialogs and the sheet use the native `<dialog>` instead of the planned Radix Dialog.
- The Profiler has no confidence field, so profile review shows coverage only.
- The 15-minute meter measures from the latest run start (a resumed job gets a fresh 15 minutes, as the worker does).
- Mapping corrections in the UI remain out of scope.

**RECORD THIS**
- **The live workspace:** with `parsewright serve` and the web UI running, run `demo/07_live_workspace.sh`, confirm the profile on the printed page, then watch the Now banner and the phase rail, and open an attempt's diff and checks.

**Follow-up, Oct 31 (owner review of the first version)**
- **Dark glass theme** replaces the light and dark pair. It has translucent panels over soft colour glows, a gradient primary button and glowing agent avatars. Every text and status pair was re-checked for WCAG AA against the lightest panel.
- **Configuration as the .conf file:** an editor-style pane with a title bar, line numbers, syntax colours and a read-only status line. "Explain settings" adds a plain-language note under each known key.
- **One raw vs parsed view:** a parser update's old-format event moved into it behind a "New format / Old format" switch. Before, it was a second, near-identical block.
- **Older runs:**
  - runs recorded before the event labels showed every line as Orchestrator and their phases as not started. `web/lib/legacy.ts` reads those text lines once, in order (display only), so they show the agents, attempts, proposals as settings and merged check reports;
  - a run past approval never shows an earlier phase as not started;
  - an update recorded before structured `changes` shows its stored diff as rows, without markers.
- Playwright: 14 passed. New tests: an unlabelled older run, and an older update's diff.

## 2026-10-31 — Phase 10: Docker setup for judges, README, demo preparation (in progress)

**Built**
- **One command (`make up`, `scripts/up.sh`):**
  - `.env` is created from the template, and every placeholder password is replaced with a random one;
  - Splunk and PostgreSQL start and become healthy;
  - Splunk is then prepared from inside its own container (`scripts/splunk_bootstrap.py`, port 8089 stays unpublished): the `pw_test` index, the three no-inheritance roles and users from lab-findings Q9, the CIM add-on installed from `lab/` with its index macros set to `(index=pw_*)`, and one fresh 7-day token per account. The tokens are written into `.env` by `scripts/env_set.py` and never printed;
  - the engine and the UI start, and the engine becomes healthy.
- **`make first-run`:** uploads the bundled synthetic VPN log and follows it to the approval report, using only the standard library.
- **Docs:**
  - the README quick start rewritten for judges (Docker, `make` and Python 3 only); every stale "planned" label corrected; a screenshot from synthetic data;
  - `docs/demo-script.md`, a timed 3-minute script built from the `demo/` scripts;
  - the hackathon checklist ticked where verifiable.
- **CI unblocked:** `npm audit` now covers the packages the UI ships (`--omit=dev`): 0 vulnerabilities. The ESLint `minimatch` advisory is residual risk R11, to be revisited on Nov 10.

**Test results**
- pytest: 427 passed (9 new for the two scripts that write `.env`, including refusals of every key other than the three tokens and of quoting or shell characters).
- Playwright: 14 passed. pre-commit, bandit and pip-audit clean.
- `appsec` final sweep: gitleaks over the full history (46 commits) clean, no internal names or private IPs, every port bound to 127.0.0.1. No High findings. Fixed:
  - two Medium: a JWT-shaped literal in a test, and a 90-day token life;
  - four Low.

**Not verified yet**
- The stack has not been run here: this host's user cannot reach Docker. The clean-VM test (`make env`, set `LLM_API_KEY`, CIM package in `lab/`, `make up`, `make first-run`, timed) is the owner's step, as planned.
- Image digests and the CIM package checksum are not pinned (residual risk R12): the digests could not be fetched from this host.

## 2026-11-02 — Phase 7c: Logs without a truth manifest

**Why:** the owner pointed out that requiring a hand-made answer key for every upload contradicts the product: drop in raw logs, and the agents do all the work. The manifest was only ever the Validator's answer key, so the agents are unchanged and only the judge gained a second mode.

**Built**
- **Upload just the log** (UI, API, CLI). A generator sample is recognised by its content hash and checked against its own manifest from the repo; any other log is validated mechanically. The upload form has no manifest field.
- **Mechanical Validator** (`validator/mechanical.py`), on every event in Splunk:
  - the count equals the records in the file;
  - each `_time` equals the time written in its own raw line, read by code with the add-on's `TIME_PREFIX`, `TIME_FORMAT` and `TZ`;
  - a timestamp's zone is decided by code (an epoch or a trailing `Z`/offset carries one), and a zone-less one must use the zone a human stated on the upload form or in profile review. The run pauses for it, even with review skipped, and also mid-build if code finds no zone where the profile claimed one;
  - every value appears exactly in its own line and does not run into another field;
  - CIM: membership by the add-on's tags, required fields filled, allowed values, constants (single-source fields only), child datasets;
  - parser updates: production's output on the registered samples is snapshotted at Diagnose, and the patch must reproduce it exactly.
- **CIM meaning guards, in both modes:** every CIM value must occur in its own event or be an allowed CIM value; no source field may feed both ends of a pair (`src`/`dest`, `*_in`/`*_out`). A manifest only lists the fields its source has, so these were unchecked before.
- **Approval report:**
  - it says how the run was validated;
  - it lists the agents' decisions: how the timestamp is read, with the first event's result; field meanings; each source value → CIM value with counts;
  - the counts are matched per event across the CIM layer, so `action=accept → allowed` shows even though `action` is overwritten, and a two-source EVAL shows `result=failure`, `verdict=deny` per event.

**Test results**
- `pytest`: 479 passed (69 new):
  - code reads every fixture's timestamps exactly as generated;
  - a wrong timezone shows as the exact 9-hour offset;
  - greedy, invented and untrimmed values refused;
  - CIM gaming caught with no manifest;
  - the zone decided by code, not the profile (the run goes back to review);
  - the stated timezone enforced;
  - updates without a manifest must reproduce production exactly;
  - fixture auto-match;
  - a profile can't be confirmed without a zone when one is needed;
  - the two meaning guards on the lab's own bad proposal.
- Playwright: 15 passed. New: the decisions section and timezone prompt render log text as text, and confirm is refused without a zone.
- **`appsec`: two High, six Medium and nine Low, all fixed with tests except where noted.**
  - H1: a faked constant `action` passed, because variety was read after the CIM layer. It now comes from a pre-CIM snapshot.
  - H2: parser updates never paused for a timezone. An unstated zone now fails, and runs turn that into the pause.
  - The rest are in the threat model's review history. L8 is only partly fixed: a log field named `t` is residual.
- **Lab, on fresh synthetic logs uploaded with no manifest.** The generator's truth was kept aside, unseen by Parsewright, and compared afterwards:
  - **`e9d88e5d` (firewall) and `99d2999e` (VPN, Tokyo time):** both paused for a timezone. Right for the VPN log, wrong for the firewall: the Profiler said "no zone" for the epoch `1792483254000`. Fixed: code reads the example.
  - **`3a25cb6a` (firewall, 51k tokens):** passed; every time exact. It showed that the value pairs were empty when `action` overwrites itself (fixed with the per-event match).
  - **`8a4e3c10` (VPN, zone stated, 69k):** passed with exact times, but the truth comparison found wrong meanings: `src_port ← dest_port`, `bytes_in ← bytes_out` and an invented `rule=vpn-access`. These would also have passed with a manifest, which doesn't list those fields. That is the two new guards. **Do not approve this job.**
  - **`22ffab37` (VPN, 103k):** failed. The mechanical constant check called the correct `dest = gateway` on logins faked, because the EVAL also reads `dest_ip` for sessions. Fixed: constants are judged only for single-source fields.
  - **`67d6aa0e` (firewall, 66k):** passed; times and mappings match the truth; `accept → allowed` ×171 and `drop → blocked` ×69.
  - **`cb9e11fc` (VPN, Asia/Tokyo stated, 51k):** passed CIM on attempt 2; every time exact in Tokyo time; every mapping matches the truth (`dest = coalesce(dest_ip,gateway)`, `src ← src_ip`, `transport ← proto`).
- **The demo with the CIM mapper's sharper instruction:**
  - `demo/08_log_only.sh` run before that instruction (`d9996834`): it passed every check, yet its decisions showed `user ← rule`, `bytes_out ← ts` and a constant "unknown firewall". These are mechanically clean but meaningless, so the mapper is now told to leave a CIM field unmapped rather than fill it from an unrelated field.
  - Run again (`12e87e98`, 48k tokens): the mapping equals the hidden truth exactly (`action`, `transport`, `src`, `src_port`, `dest`, `dest_port`, `bytes`, `rule`, `dvc`), with `bytes_in`, `bytes_out` and `user` reported as not in source, and `accept → allowed` ×161, `drop → blocked` ×79.

**Cut or deferred**
- What a log without a manifest cannot prove is meaning: a wrongly stated timezone, or a value mapped to the wrong but allowed CIM value (threat model R13). The approval report lists those decisions for the approver.
- Multi-line logs count records as lines where a timestamp starts; no multi-line fixture exists to run it in the lab.
- An update's new samples without a manifest inherit production's `TZ` and are not asked again.
- Jobs from before the fixes are left for the owner to reject in the UI: `e9d88e5d` and `99d2999e` (profile review), `3a25cb6a`, `8a4e3c10` and `d9996834` (awaiting approval, superseded or wrong meanings). `67d6aa0e`, `cb9e11fc` and `12e87e98` are the good ones.

**RECORD THIS**
- **Just the log:** with the engine and UI running, `demo/08_log_only.sh`. A fresh firewall log alone is built and proven on every event; the report shows the agents' decisions. Then `demo/08_log_only.sh timezone`: a VPN log in local time pauses in profile review and asks which zone it is in.

## 2026-11-03 — Release check before merging to main

**Done**
- Final checks on `dev` at `644222e`, with no code changes since Phase 7c.
- Demo video recorded (2:50, 1920x1080) from the web UI on the lab runs listed under Phase 7c and Phase 7: the fix loop, the guardrail gate, the injected log, a log uploaded alone with its decisions, the timezone pause, a parser update and the TA registry. Captions only; the approval dialog is opened and cancelled, so no job was promoted for the video. The link goes into the README at submission.

**Test results**
- pytest: 479 passed. Playwright: 15 passed.
- pre-commit (ruff, gitleaks, file checks), ESLint and `tsc`: clean.
- bandit: no findings. pip-audit: no known vulnerabilities. `npm audit --omit=dev`: 0 vulnerabilities.
- gitleaks over the full history: no leaks.
- semgrep was not run locally (not installed on this host); it runs in CI.

**Still open (owner)**
- CI green on `dev`, then the pull request `dev` → `main`.
- The clean-VM test of `make up` and `make first-run` (Phase 10).
- The video link in the README, and the submission by Nov 4, 9:00 PM ET.

## 2026-11-04 — Clean-VM test (Phases 5 and 10 closed)

**Done**
- Ran the judges' path from a clean clone of `main` on a fresh Ubuntu 26.04 VM: `make env`, `make up`, `make first-run`, then approval through the engine API.
- `make up` finished, `make first-run` reached `awaiting_approval`, and approving run `7d97662d` ended `done`: smoke test PASS (20/20 events), `TA-parsewright-acme-vpn` 1.0.0 in the registry and installed in Splunk, UI answering HTTP 200.
- The test found bugs that only a clean install shows, all fixed:
  - the engine image did not copy `README.md`, which `pyproject.toml` names, so the image could not build;
  - the Splunk roles made by the bootstrap lacked `list_all_objects`, so `_reload` failed with a 403 (lab-findings Q9); the search role needs it too, for the config reads at promotion;
  - the bootstrap could ask for tokens before the KV store was ready (HTTP 503), and now waits for it;
  - `up.sh` gave up at the first `unhealthy` reading, and now waits until its timeout and checks Splunk again after the CIM restart;
  - `sudo make up` left `.env` owned by root, and is now refused with a pointer to `DOCKER="sudo docker"`.
- Free disk requirement raised to 40 GB.

**Test results**
- pytest: 483 passed. Playwright was not re-run: nothing under `web/` changed.
- pre-commit on every changed file: clean.

**Cut or deferred**
- Approval was run through the engine API, the same endpoint the UI's Approve button uses; the UI was checked by HTTP status only, not in a browser, on the VM.
- Pinning images by digest stays open (threat model R12).

## 2026-11-18 — Phase 12: Hardened runtime, settings store and vault (in review)

**Done**
- Docker: separate networks (Splunk reaches nothing but a TCP relay to its port 8089), PostgreSQL published only with the `cli` profile, Docker secrets for the KEK and database passwords (`make secrets`), limits, `tmpfs` with `noexec`, healthchecks, an optional `https` profile (Caddy, HSTS). Supply chain: every image pinned by digest, `engine/requirements.lock` installed with `--require-hashes`, CycloneDX SBOM and a Trivy gate in CI (threat model R12 closed).
- Settings service (`settings/`) and vault (`secrets/`, AES-256-GCM envelope encryption, `rotate-kek`); `config.py` is the only module that reads `os.environ`; `parsemaxxing settings import-env` moves a v1 `.env` into settings and the vault; `LLM_API_KEY` and `SPLUNK_*_TOKEN`, when set, win over the vault. `rotate-kek` runs as the app role; a KEK is adopted only by a vault with no secrets; the `migrate` service no longer gets the KEK.
- Ledger hash chain with `parsemaxxing ledger verify` and `ledger head` (an anchor for `--expect-head`); encrypted backups (`make backup` / `make restore`, `parsemaxxing backup` / `restore`) with a checksum and ledger-head file beside each (restore refuses a missing or mismatched one), 30-day pruning, a minimal environment for `pg_dump`, `pg_restore` and `age`, and a round-trip job in CI.
- API errors in one envelope with a request id; the web UI reads it. Error logs carry only the exception type and the request id; request bodies refuse unknown fields; URL settings refuse a user name or password. `make up` refuses a non-loopback `HTTPS_BIND` without `PMX_ALLOW_UNAUTHENTICATED_NETWORK=yes` and only warns when `LLM_API_KEY` is missing from `.env`.

**Test results**
- pytest with PostgreSQL: 715 passed, 1 skipped (the real `pg_dump | age` round trip, which needs those tools; it passed once in a container). Playwright: 18 passed. bandit, semgrep, pip-audit and npm audit clean; `scripts/restore_test.sh` passed in a scratch stack.

**Cut or deferred**
- Per-job settings snapshots (the snapshot function exists; settings are read at process start), the wizard listing removable `.env` keys (Phase 15), the package store in backups (Phase 17b), the `pgvector/pgvector` image switch (Phase 20; the collation change needs a REINDEX plan), `make relay-test` (with the relay), TLS verification by default to Splunk (R2, still off), the R11 dev-dependency update.
- New residual risks R17 to R22: Splunk container keeps `sudo`, Caddy runs as root with two capabilities, Debian packages not pinned by version, no external anchor for the ledger chain, an empty vault adopts the first KEK, three base images under 14 days old.

## 2026-11-19 — Phase 13: Authentication and RBAC (in review)

**Done**
- Local accounts (Argon2id, the project's own 672-entry common-password list, smaller than a published top-10k list), lockout per user name (5) and per IP (20) with backoff from 60 s doubling to 900 s, TOTP MFA required for admins by default (replay guard, 10 single-use recovery codes), server-side sessions in `__Host-pmx_session` (idle 30 min and absolute 12 h as settings, rotation, revocation), and the Origin check against the `WEB_ORIGINS` list plus `X-Parsemaxxing: 1`.
- A deny-by-default route policy registry, checked at startup and by a role-matrix test of every route; `auth_events` as an append-only hash chain checked by `ledger verify`; `jobs.created_by`; a one-time setup token shared by every engine worker (`make setup-token` issues a new one); break-glass `parsemaxxing admin reset`.
- `pmxt_` API tokens (hashed, 1 to 90 days, role at most the creator's, effective role the lower of token and owner, revoked on password change, role change, disable and admin reset). `run`, `update`, `approve`, `reject`, `promote`, `rollback` and `kill` now go through the API with a token from `PARSEMAXXING_API_TOKEN` or `--token-file`, so `run`, `update` and `promote` need `serve` running. New admin route `POST /tas/{app}/rollback` (sandbox only).
- Screens: sign in, MFA step, recovery code, setup, MFA enrolment, account security, API tokens, users and audit log, with `<AdminOnly>` on admin controls. The engine trusts `X-Forwarded-For` only from the web container, and the web container forwards it only when the `https` proxy's `X-Pmx-Hop` secret matches (checked live: Caddy replaces a forged value). An open event stream re-checks its credential every 15 s.

**Test results**
- pytest with PostgreSQL: 828 passed, 1 skipped (the `pg_dump | age` round trip). Playwright: 52 passed, including axe scans as admin and viewer and the proxy-hop tests. bandit, semgrep, pip-audit and npm audit clean. Caddy replacing a forged `X-Pmx-Hop` was checked live in a throwaway container.
- pre-commit on every changed doc: clean (gitleaks, whitespace, end of file, merge conflicts, private keys).

**Cut or deferred**
- Idle-timeout warning banner (must ship with the Phase 15 shell, WCAG 2.2.1), QR code at MFA enrolment, Reset MFA and Unlock routes for admins (Phase 15), the kill-switch control in the UI (Phase 16), and an end-to-end test against a real engine (the Playwright tests mock it).
- UX review must-fixes (Turn off MFA hidden while MFA is required, "Sign in as someone else" on the MFA, recovery and enrolment steps, times with a named zone) are in the working tree with tests, not yet committed at the time of this entry.
- `make first-run` and the `demo/` scripts now send an admin API token from `PARSEMAXXING_API_TOKEN`; without one they stop with a message.
- Exposure beyond localhost still refused until Phase 14. New residual risks: lockout of a named account for up to 15 minutes (R23), the audit log shows sign-in IPs to viewers (R24, owner decision to confirm), no idle warning (R25). R1 and R10 closed.

## 2026-11-20 — Phase 14: LDAP (in review)

**Done**
- Directory sign-in with `ldap3` 2.9.1: LDAPS or StartTLS only, only the uploaded CA bundle trusted, host name checked, TLS 1.2 minimum; ordered servers with failover on transport errors only, never to plain LDAP. RFC 4515 escaping of every `{username}`; exactly one entry (a size-limit stop counts as more); empty, control-character and SASLprep-failing passwords refused before any connection.
- Groups by `member_of`, `member` (recursive: cycle guard, 8 levels, 1000 groups) or `ad_nested`; highest mapped role, no mapped group means no access. Directory rows (migration 008) bound to `entryUUID`, `objectGUID` or the DN; role re-evaluated at each sign-in; directory sessions capped at `ldap.session_max_hours` (12) and revoked when LDAP is turned off or the servers or CA change. Every failed sign-in held to `auth.failure_min_seconds` (1.0 s).
- Admin screen at `/settings/authentication` with Test connection and Test a user lookup. The bind password is write-only (vault); changing servers or the CA needs it and the admin's own password again, and the audit row records the new server URLs.
- Fail-closed choices, owner decision to confirm (threat model R29): no "directory down" banner on sign-in, no API tokens for directory users, MFA rules cover directory users, outages not counted toward lockout, only local admins count for the last-admin rule, a directory name equal to a local name refused.

**Test results**
- LDAP tests: 79 in `auth/test_ldap.py` (mocked directory, in `make test`) and 23 in `auth/test_ldap_integration.py` against a real OpenLDAP (`make ldap-test`, new CI job `ldap-test`; the image uses a digest-pinned Debian base, the `slapd` package version is not pinned).
- pytest with PostgreSQL: 930 passed, 1 skipped (the `pg_dump | age` round trip); this includes the 23 OpenLDAP integration tests, also run with `make ldap-test` (23 passed). Playwright: 66 passed. bandit, semgrep, pip-audit and npm audit clean.

**Cut or deferred**
- `ad_nested` is tested against a mock only (R27). `ldap3` is unmaintained since 2021 and `pyasn1` is pinned `<0.7` (R28; replace with `python-ldap` if `pyasn1` 0.7 lands or a CVE appears). Test connection can probe ports on the engine's network (admin-only, audited; R26).
- Exposure beyond localhost is still refused by `make up` (R1). The owner's test against the lab directory is not done yet.

## 2026-11-29 — Phase 15: App shell and UX architecture (in review)

**Done**
- Engine: `api/settings_api.py` (settings groups with schemas, values with their source, `PUT` per group with `expected_version`, history, export, import plan and apply bound to the plan hash, LLM and sandbox Splunk tests). Secret fields are write-only into the vault; the `auth` group needs the admin's password; changing the LLM base URL or the Splunk host and port needs the stored secrets again and is never done by an import. `api/shell.py` (`/setup/status` checklist with `unknown`, KEK backup acknowledgement tied to the KEK in use, `/security/health` and verify, `/about`, `/needs-you`, `/search`), migration 009, the `ui` settings group, admin Reset MFA and Unlock, `POST /auth/session/extend`.
- Activity rules: `GET /auth/me`, GETs with `X-Pmx-Background: 1` and the open run stream do not count as session activity, so an open tab still reaches the idle timeout; failed sign-ins wait out their padding on the event loop after closing their database connection.
- Web: app shell (sidebar, top bar, environment switcher, search with `Ctrl K` / `Cmd K` only, "Needs you" bell, user menu with theme, idle banner in the sticky header), Overview with the setup checklist, runs board at `/runs`, first-run wizard at `/setup/continue` (LLM provider, sandbox Splunk, KEK backup, production shown as planned), Settings: General, LLM provider, Sandbox Splunk, Users (Locked, Unlock, Reset MFA), Security health, Settings history, About, export and import; light and dark themes; the v1 run screens rehomed, `/tas` headed "Add-ons", API tokens with a "Mine" filter.
- Devops: the engine image records its git commit (About); `scripts/backup_index.sh` keeps empty name markers in `backups/index`, mounted read-only into the engine for the backup age; the web image carries `THIRD_PARTY_NOTICES.md`.

**Test results**
- `make test` (pytest, engine and repo): 975 passed, 1 skipped, 23 deselected (the OpenLDAP tests). `make ldap-test`: 23 passed.
- Playwright (mocked engine): 108 passed, including axe on 22 screens plus the open bell, menu and search as admin and viewer in light and dark, and the contrast of every text and status token pair in both themes.
- `make lint` clean; `make security`: bandit no issues, semgrep clean, pip-audit and npm audit no known vulnerabilities, gitleaks over 128 commits no leaks.
- `ux` review (`docs/ux/reviews/15.md`): three blocking items (idle banner out of view on a scrolled page, single-key shortcuts, run workspace sticky offset), all fixed. appsec web review: no High or Medium; three Lows (run stream reopen counted as activity, backup index ignored `PMX_BACKUP_DIR`, KEK step without the scrollback warning), all fixed.

**Cut or deferred**
- MFA QR code at enrolment (no QR library in the tree, none added), customer switcher (Phase 17), LLM presets (Phase 16), public URL, allowed origins and removable `.env` keys on General (needs an engine API), filters and CSV export on Audit log and API tokens beyond "Mine", a Profile page, the `ux` follow-ups listed in the review.
- The idle banner uses the browser clock (R25 open for that part). Security health is admin-only (owner decision whether viewers may read it). The owner's walkthrough on a clean install is not done yet.
- R25 closed except the browser clock; R23 and R21 updated; the Splunk Test as a port oracle accepted under R26. Exposure beyond localhost is still refused by `make up`.

## 2026-11-29 — Phase 16: LLM providers and per-agent models (in review)

**Done**
- `engine/parsemaxxing/llm/`: one `complete(schema, messages, budget)` interface over an `openai` SDK adapter (`openai_compatible`, `azure_openai`) and an `anthropic` SDK adapter (`anthropic` 2.8.0, hashed lock); 9 presets; a capability probe (strict JSON schema, then tool call, then JSON mode with validation, no SDK retries); a primary and fallback model per agent, the fallback only on infrastructure errors and never for bad output. SDK clients never follow redirects; a hosted provider needs https. Provider names appear only as preset data.
- Registry and budgets: migration 010 (`llm_providers`, `llm_assignments`, `cost_usd` on `jobs` and `usage`), routes `/llm/presets`, `/llm/providers` (keys write-only in the vault), `/llm/providers/{id}/test`, `/llm/agents`, `/llm/usage`, audited in `auth_events`. One `llm_call` ledger event per call (no prompt or reply); per-run token and cost caps kept across a resume, a daily cost cap across providers, per-provider slots.
- Egress: `data_policy.hosted_models_allowed` at platform, environment and client scope, default false until masking (Phase 21). Runs are refused at upload (409 with the reason), at claim and at the LLM client's one choke point. With an empty registry the `llm` settings are the hosted provider `default`, so `make first-run` and the API demos now need hosted models allowed or an on-prem provider; `scripts/first_run.py` prints the engine's reason.
- Web: LLM providers and agents (providers, add and edit with presets, Test per mode, Remove, agents with primary and fallback, kill switch with confirmation), a kill-switch banner on every page, Budgets and Data policies; setup checklist item `data_policy`.

**Test results**
- pytest: 1115 passed, 1 skipped, 1 failed (`auth/test_ldap.py::test_padding_holds_no_worker_thread`, a timing test that also fails about 1 run in 4 on `main`; not caused by this phase). `make ldap-test`: 23 passed. Playwright (mocked engine): 127 passed.
- `make lint` clean; bandit, semgrep, pip-audit, npm audit (0 vulnerabilities), npm audit signatures and gitleaks (136 commits, no leaks) clean; compose config valid; the engine image builds with the new lock.
- appsec: High H1 (a forbidding environment scope was ignored), Mediums M1 to M4 (redirects, plain http for hosted, run caps reset on resume, no stored policy meant allowed) and Lows L1, L2, L4, L7, L8 fixed.

**Cut or deferred**
- Per-customer data policies (Phase 17, jobs carry no scope yet), masking at the choke point (Phase 21), budget hits per run (Phase 19).
- Residual risks: R30 hosting flag declared by the admin (L3), R31 cost caps approximate (prices default to 0, L6; one call can overshoot the run cap; a bad-output fallback can be called again within the retry cap; a job stopped by the daily cap waits without a reason shown), R32 a removed provider's vault secret is overwritten, not deleted (L5), R33 `run --local` has no egress check. Probe errors show raw exception class names (`ux` review L8, handed off).
- Owner actions open: enter API keys for two providers in the lab UI and run Test; confirm the hosted-off default. The two-provider acceptance runs against fake SDK clients until then.

## 2026-12-03 — Phase 17: Customers, environments and topology (in review)

**Done**
- Migration 011 (`customers`, `environments`, `environment_customers`, `nodes`, `credentials`; `jobs` gains `customer_id`, `sandbox_id`, `kind`). The v1 Splunk is the sandbox `lab` (not `local-sandbox`, because settings, vault and URLs already use `lab`), with one virtual, read-only node from Settings → Sandbox Splunk. Routes in `api/environments_api.py` (viewer reads, admin-session writes, every write audited; another environment's ids are 404); settings scopes come from the tables.
- `environments/`: discovery from one search head (nothing stored until ticked; the token only on the entry node), node connection tests (dns, tcp, tls, auth, capabilities, version, roles, token expiry; TLS verified by default, a CA per node, no redirects, 30 s per node, 120 s for "test all"), `net.check_url` against SSRF, the supported versions and CIM table in `versions.py`, the role script with the read role's indexes, and the tenant base-search helper (adversarially tested; overlaps and shared indexes refused; no production search calls it yet).
- Egress per job: a job with a customer is checked at the platform, its sandbox, every environment the customer is in and its client scope when shared; a job without a customer at every stored scope. Only `lab` runs jobs until the worker builds a client per sandbox.
- Web: Environments and Customers, environment pages (Overview, Connection, Credentials, Clients and indexes, Sandbox, Data policy, History, Danger zone), the add-environment wizard, the customer and environment switcher from the engine, a Customer picker on New run.

**Test results**
- pytest with PostgreSQL: 1342 passed, 1 skipped (the `pg_dump | age` round trip); this includes 115+ unit tests in `tests/environments/`, the API and acceptance tests for environments and the T16 adversarial cases. `make ldap-test`: 23 passed. Sign-in timing tests (`test_padding_holds_no_worker_thread`, `test_failed_sign_ins_are_padded_to_the_minimum`) failed now and then under heavy machine load and passed on their own.
- Playwright: 100 passed on a temporary port (a11y, environments, flow, ldap, llm, shell, xss). `auth`, `proxy`, `proxy-hop` and `settings` specs hard-code ports 3100/3101, which leftover local servers held; CI runs them.
- ESLint, TypeScript, pre-commit, bandit, semgrep, pip-audit, npm audit (signatures verified) and gitleaks (full history): clean. `docker compose config` valid; the engine image builds.
- appsec: High P17-H1 (discovery token stored on every reported node) and P17-H2 (a run without a customer skipped other scopes), Medium P17-M1 (no overall deadline or body cap on node calls) and Lows P17-L1 to P17-L6, all fixed. `ux` review (`docs/ux/reviews/17.md`): three blocking items (focus under the sticky header, the wizard resuming from the switcher's `env`, confirmations without context), all fixed.

**Cut or deferred**
- Cut: the 15-minute scheduled connection test (button only) and per-environment export and import. Not built: runs on sandboxes other than `lab`, delivery and the relay (Phase 18), the CIM library (17c), per-client data-policy rows in the UI, the "Also registered in" notice and a re-discovery diff; the `ux` follow-ups listed in the review.
- Residual risks: R34 (read role keeps `_internal`, `list_all_objects` and `rest_properties_get` until Q16), R35 (deployment server clients name themselves: marked unverified, no token), R36 (shared-index list needs owner review); R26 extended to Splunk node tests; R2 still open for the sandbox `lab`.
- Owner actions open: run the role script on the lab, enter the tokens, and run discovery and the node tests against the lab topology (SHC, HFs, HF-DS, DS for HFs, indexers). Until then they run against fake transports only.

## 2026-12-04 — Phase 17b: Add-on version control (in review)

**Done**
- `engine/parsemaxxing/ta_store/`: a write-once, content-addressed package store (`<sha256>.tgz`, 0444, hard link that never overwrites, no delete method, hash checked on every read), an in-memory package viewer (caps, exact path match) and a version compare (files, `.conf` stanza and key rows, side-by-side text rows, capped). Store root `PARSEMAXXING_TA_STORE`, Docker volume `ta-store`. Migration 012: version metadata set at insert only (`parent_version`, `test_sha256`, `changelog`, `approved_by`) and the insert-only `ta_artifacts` table instead of a `store_key` column, so no version row is ever updated. v1 packages move into the store at the end of `parsemaxxing migrate` (also `parsemaxxing addons migrate-store`), one `store_migration` event per version.
- Masked regression sets with a minimal masker pulled forward from Phase 21 (`masking/`, per-set random key, no map stored): made when a run passes, kept only when the secret scan is clean, the independent survivor check finds no original token, the final checks pass on it and the approval names its SHA-256. Updates re-test against it, else the v1 kept samples, else a visible note.
- `/addons` API and CLI (`versions`, `show`, `diff`, `download`, `rollback [environment]`, `approve --masked-sha256`): view, compare, download with `SHA256SUMS` (audited), deprecate and undeprecate, revert on the sandbox `lab` only (409 naming Phase 18 elsewhere). `/tas` routes kept as aliases. `make backup` / `make restore` and the CI `restore-test` include the store.
- Web: Add-ons list, add-on page (timeline, lineage tree, where it runs: `lab` only), version page (files, escaped viewer, download with an in-browser hash check, revert, deprecate), compare page; `/tas` redirects to `/addons`; "Masked regression set" on the approval report.

**Test results**
- pytest with PostgreSQL: 1915 passed, 1 skipped, 3 xfailed (the three xfails are digit-only values that `survivors` skips by design; the masking rules cover them). Adversarial, masking and `ta_store` tests: 577 passed, 1 skipped, 3 xfailed. `make ldap-test`: 23 passed.
- Playwright (mocked engine): 183 passed. `restore_test.sh` round trip with the store: passed locally (forged store backups refused; a backup with a missing or changed package fails).
- `make lint`, `make security` (bandit, semgrep, pip-audit, npm audit, gitleaks full history): clean. `docker compose config` valid; engine image builds. A manual screen-reader pass was not done.
- appsec: High P17b-H1 (masked set could keep real values), Mediums P17b-M1 to M4 (integrity alert on every path, run package download audit, non-Latin tokens, approval binds the masked hash) and Lows P17b-L1, L2, L4 to L10 fixed; L3 open (R37). `ux` review `docs/ux/reviews/17b.md`.

**Cut or deferred**
- Cut: compare with installed (Phase 18; shown as planned). Not built: revert per production environment (Phase 18), masking for drift and discovery with the vault key and the encrypted map (Phase 21), collapsing folders in the file tree, `ux` follow-ups F2 to F5 and F10 to F15. The manual screen-reader pass is not done (owner or qa before merge). `parsemaxxing backup` stays database-only.
- Residual risks for the owner to accept: R37 revert accepts an admin API token while sandbox-only (P17b-L3), R38 the store is write-once by code, not by the filesystem, R39 masking misses are permanent, R40 restore parses a backup that is not sender-authenticated.
- Owner action open: check the store migration report on the lab registry.

## 2026-12-08 — Phase 17c: Parsing coverage (in review)

**Done**
- CIM library: an admin uploads `Splunk_SA_CIM` per version (6.3.0 to below 9.0.0, optional Splunkbase SHA-256), read in memory through a safe tar reader with a counting decompressor (only `default/app.conf` and the data model JSON), bytes in the write-once package store, insert-only `cim_packages` and `cim_models` (migration 013, which also lets platform events have no job). Exact-version match per environment with the block message, local changes per model (pending Q21), package or modified definitions, install on the sandbox `lab` with a confirmed SHA-256, refused while a run is active. Settings group `cim` (`min_fit` 0.5, `library_required` false).
- Automatic data model selection: code's format hint goes to the Profiler, code scores every model from `fieldsummary` value profiles, the CIM mapper selects, `fit.check_selection` bounds it (one retry, one return to selection per run), a no-fit log is built without CIM; "Data model selection" in the approval report, `jobs.cim_version` and `jobs.cim_definitions`.
- Spec bundles collected from the sandbox through read-only volume subpath mounts or uploaded, a spec parser and a per-version key table in the gate (unknown keys blocked, deprecated warned, a missing bundle is a visible skip). Format matrix: detection by code for every 7.17 format and encoding, new gate keys, per-format Validator counts, XML only through `defusedxml` 0.7.1, `.xml`/`.tsv` and UTF-16/Latin-1 uploads kept as uploaded, 27 synthetic fixtures with adversarial variants ([formats.md](formats.md)).
- API (`/cim/library`, `/environments/{eid}/cim`, `/specs`; admin session for every write, audited) and web: Environments → CIM library, version and model pages, Spec bundles, the CIM and versions tab with the install dialog, the profile review format check, "Data model selection" in the report, `.xml`/`.tsv` on New run. Backups verify `cim_packages` keys too.

**Test results**
- pytest with PostgreSQL (`engine/tests` and `tests`): 2769 passed, 1 skipped, 3 xfailed; LDAP integration: 23 passed.
- Playwright (mocked engine): 206 passed.
- `make lint`: clean. `make security`: bandit, semgrep, npm audit, npm audit signatures and gitleaks (full history) clean; pip-audit flags `filelock` 4.2.12 (dev tooling only, pulled in by `virtualenv`; fixed in 4.3.0), not a shipped dependency.
- appsec, first pass: Mediums P17c-M1 (tar header bomb buffered before the caps) and P17c-M2 (install bytes not the checked bytes; no checksum step), Lows L1 to L8 (L4: the constraint check in `check_selection`), all fixed. Second pass: those confirmed fixed, no XSS in the web, and three new findings fixed: P17c-M3 (the 65 MB web proxy body limit allowed pre-auth memory and tmpfs exhaustion; now only the CIM, spec and upload routes stream through `route.ts` with a 64 MiB cap, and the engine authenticates before reading an upload body), P17c-L9 (safe-tar header allowance per member), P17c-L10 (constraint `ledger_platform_events`; `Store.event` refuses `job=None`). The CIM install binds to the hash shown; the admin attests the checksum comparison with a checkbox (R41).
- `ux` review `docs/ux/reviews/17c.md`: three must-fix items fixed (fallback wording instead of "parsing-only", the checksum tick reset on a version change, the flagged-choice line near Approve). Follow-ups F4 to F18 open; the manual screen-reader pass (NVDA, Orca) is not done.

**Cut or deferred**
- No format was cut. Open: `ux` follow-ups F4 to F18 and the manual screen-reader pass. No CLI for CIM or spec writes (admin session only). Deferred: the deployment plan re-check against a target environment's CIM definitions and Splunk version (Phase 18), CIM and spec knowledge chunks (Phase 20). Lab evidence for the formats and Q20, Q21 and Q22 is pending; the safe defaults are in use.
- Residual risks for the owner: R41 (an installed CIM package runs as code on the sandbox; the confirmed checksum is the control), R42 (`cim.library_required` false falls back to the bundled catalog), R43 (Q20 and Q21 defaults), R44 (`reason_cites_unseen` flagged, not refused), R45 (nullable `ledger.job_id` for platform events).
- Owner actions open: download the CIM packages from Splunkbase and upload them in the lab, then set `cim.library_required` to true; run `probe_formats` and `probe_cim` and review Q20 and Q21.
