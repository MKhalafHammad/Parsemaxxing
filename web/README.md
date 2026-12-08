# web

The Next.js + shadcn/ui interface, built around the actors (agents propose, code acts, Splunk judges, you approve): the runs board with "Needs you" pinned and a "New run" sheet (only the log is needed; a new TA, or an update of one Parsemaxxing promoted); the run workspace with budget meters, a "Now" banner, a clickable phase rail, each attempt's proposal, gate verdict and Splunk checks, and the live activity grouped by phase and attempt; profile review (it asks for the timezone when the timestamps carry none); the approval report (how the run was validated, the decisions the agents made, raw vs parsed with one colour per field and a CIM view, configuration as readable rows, and for an update a row diff against production with `local/` override flags); and the masked regression set the version would keep. Since Phase 15 these sit inside the app shell: a sidebar, a top bar with the environment switcher, global search, the "Needs you" bell and the user menu (theme, account, sign out), an idle-timeout warning, Overview at `/` (Needs you, setup checklist, recent runs; the board is at `/runs`), the first-run wizard at `/setup/continue` (LLM provider, sandbox Splunk, KEK backup) and the settings screens (General with export and import, LLM provider, Sandbox Splunk, Authentication and LDAP, Users, API tokens, Security health, Audit log, Settings history, About), in light and dark themes. Phase 16 added LLM providers and agents, Budgets and Data policies. Phase 17 added Environments (environment and customer lists, environment pages with Overview, Connection, Credentials, Clients and indexes, Sandbox, Data policy, History and Danger zone tabs, and the add-environment wizard), the customer and environment switcher read from the engine, and a Customer picker on New run. Phase 17b replaced the read-only TA registry with Add-ons (`/addons`; `/tas` redirects there): each add-on's version timeline and lineage, a version page with its files, an escaped file viewer, download with SHA256SUMS checked in the browser, deprecate and revert on the sandbox (admins), and a compare page for any two versions. Phase 17c added Environments → CIM library (version and data model pages, upload) and Spec bundles, each environment's CIM and versions tab (match or block, local changes per model, install on the sandbox with the full SHA-256 confirmed), the Format check card in profile review, "Data model selection" in the approval report, and `.xml` and `.tsv` on New run. It only reads job state and the ledger (live, over server-sent events) and sends the actions the engine offers to the user's role (upload, confirm profile, approve, reject, sign-in and account actions, user administration, settings saves and tests, add-on downloads, deprecation and sandbox revert). All logic lives in `engine/`. Conventions: [CLAUDE.md](CLAUDE.md).

## Run it

Node 24 LTS. With the engine running (`.venv/bin/parsemaxxing serve`):

```bash
npm ci
npm run build
cp -r .next/static .next/standalone/.next/   # the standalone server serves these
ENGINE_URL=http://127.0.0.1:8080 node .next/standalone/server.js   # http://localhost:3000
```

The build uses Next.js `output: "standalone"` (as the Docker image does), so start it with `server.js`, not `next start`.

| Variable | Default | What it is |
| --- | --- | --- |
| `ENGINE_URL` | `http://127.0.0.1:8080` | Engine API, server-side only (never sent to the browser) |
| `ALLOWED_HOSTS` | `localhost:3000,127.0.0.1:3000` | Host names the UI answers to (DNS-rebinding guard) |
| `WEB_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Origins allowed to send actions (CSRF guard) |
| `PORT`, `HOSTNAME` | `3000`, all addresses | Where the server listens. Set `HOSTNAME=127.0.0.1` to keep it on this machine; to use it from another machine, add that address to `ALLOWED_HOSTS` and `WEB_ORIGINS`, which refuse every other name |

## Safety

- The browser talks only to this app. `/api/engine/*` forwards an allowlist of engine paths server-side, refuses unknown hosts, encoded separators and cross-site actions, and adds the engine's CSRF header.
- `proxy.ts` sets a per-request CSP nonce (no `'unsafe-inline'` scripts) and refuses unknown `Host` headers on every page.
- Log text is only ever rendered as React text nodes. ESLint fails on `dangerouslySetInnerHTML`, `innerHTML`, `insertAdjacentHTML`, `document.write`, `srcDoc`, `eval` and `new Function`.

## Checks

```bash
npm run lint && npm run typecheck
npm run test:e2e            # Playwright: XSS (runs and every shell and settings screen), no diff markers, keyboard flows (runs, setup wizard), deep links, live view, shell (navigation, context, search, Needs you, idle banner, theme), settings, environments, add-ons (list, version, file viewer escaping, compare deep link, download, viewer vs admin controls), CIM library, spec bundles, CIM tab, format check and data model selection (`cim.spec.ts`), axe in both themes, token contrast, proxy and headers
npm audit --audit-level=moderate
```

The end-to-end tests need Playwright's Chromium (`npx playwright install chromium`) and its system libraries.
