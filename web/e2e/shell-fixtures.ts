import type { Page, Route } from "@playwright/test";

import { user } from "./fixtures";

// Synthetic engine answers for the Phase 15 shell and settings screens (example.com names only).
const str = (extra: object = {}) => ({ anyOf: [{ type: "string", ...extra }, { type: "null" }] });
export const GROUPS = [
  {
    group: "auth", version: 1, fields: [
      { name: "require_mfa_admins", secret: false, scopes: ["platform"], env: null, default: true, schema: { type: "boolean" } },
      { name: "idle_timeout_minutes", secret: false, scopes: ["platform"], env: null, default: 30, schema: { type: "integer", minimum: 5, maximum: 1440 } },
    ],
  },
  { group: "ldap", version: 1, route: "/auth/ldap", fields: [{ name: "enabled", secret: false, scopes: ["platform"], env: null, default: false, schema: { type: "boolean" } }] },
  {
    group: "llm", version: 1, fields: [
      { name: "base_url", secret: false, scopes: ["platform"], env: "LLM_BASE_URL", default: null, schema: str({ format: "uri", minLength: 1, maxLength: 2083 }) },
      { name: "model", secret: false, scopes: ["platform"], env: "LLM_MODEL", default: null, schema: str({ minLength: 1, maxLength: 200 }) },
      { name: "api_key", secret: true, scopes: ["platform"], env: "LLM_API_KEY", default: null, schema: str() },
      { name: "run_token_ceiling", secret: false, scopes: ["platform"], env: null, default: 200000, schema: { type: "integer", minimum: 1000 } },
    ],
  },
  {
    group: "run", version: 1, fields: [
      { name: "max_attempts", secret: false, scopes: ["platform"], env: "PARSEMAXXING_MAX_ATTEMPTS", default: 5, schema: { type: "integer", minimum: 1, maximum: 20 } },
      { name: "daily_token_budget", secret: false, scopes: ["platform"], env: null, default: 2000000, schema: { type: "integer", minimum: 1000 } },
    ],
  },
  {
    group: "splunk", version: 1, fields: [
      { name: "host", secret: false, scopes: ["environment"], env: "SPLUNK_HOST", default: null, schema: str() },
      { name: "port", secret: false, scopes: ["platform", "environment"], env: "SPLUNK_PORT", default: 8089, schema: { type: "integer", minimum: 1, maximum: 65535 } },
      { name: "search_token", secret: true, scopes: ["environment"], env: "SPLUNK_SEARCH_TOKEN", default: null, schema: str() },
      { name: "deploy_token", secret: true, scopes: ["environment"], env: "SPLUNK_DEPLOY_TOKEN", default: null, schema: str() },
    ],
  },
  { group: "ui", version: 1, fields: [{ name: "default_theme", secret: false, scopes: ["platform"], env: null, default: "system", schema: { type: "string", enum: ["system", "light", "dark"] } }] },
];

type F = { source?: string; read_only?: boolean; secret?: boolean; set_here?: boolean; settable_here?: boolean; value: unknown };
const field = (f: F) => ({ source: "default", read_only: false, secret: false, set_here: false, settable_here: true, ...f });
const view = (group: string, fields: Record<string, F>, version = 1, environment = "") => ({
  group,
  scope: { environment, client: "", level: environment ? "environment" : "platform" },
  version,
  fields: Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, field(v)])),
});
export const secret = (set: boolean, extra: Partial<F> = {}) => ({ secret: true, value: { set, updated_at: set ? "2026-11-16T10:00:00+00:00" : null }, ...extra });
export const VIEWS: Record<string, ReturnType<typeof view>> = {
  auth: view("auth", { require_mfa_admins: { value: true }, idle_timeout_minutes: { value: 30 } }),
  llm: view("llm", { base_url: { value: "https://llm.example.com/v1", source: "platform", set_here: true }, model: { value: "muse-spark", source: "platform", set_here: true }, api_key: secret(true, { source: "platform", set_here: true }), run_token_ceiling: { value: 200000 } }, 4),
  run: view("run", { max_attempts: { value: 3, source: "environment variable", read_only: true }, daily_token_budget: { value: 2000000 } }),
  splunk: view("splunk", { host: { value: "splunk.example.com", source: "environment", set_here: true }, port: { value: 8089 }, search_token: secret(true, { source: "environment", set_here: true }), deploy_token: secret(true, { source: "environment", set_here: true }) }, 2, "lab"),
  ui: view("ui", { default_theme: { value: "system" } }),
};

export const SETUP_ITEMS = (done: Record<string, boolean> = {}) =>
  ["admin_created", "admin_mfa", "llm_configured", "llm_tested", "splunk_configured", "splunk_tested", "kek_backup_acknowledged"]
    .map((id) => ({ id, done: done[id] ?? ["admin_created", "admin_mfa"].includes(id), blocked: false, optional: false, planned: false, reason: done[id] ? "" : "Not tested yet." }))
    .concat([{ id: "production_environment", done: false, blocked: false, optional: true, planned: true, reason: "Planned (Phase 17)." }]);
export const setupStatus = (done: Record<string, boolean> = {}) => {
  const items = SETUP_ITEMS(done);
  return { complete: items.every((i) => i.done || i.optional), items };
};

export const NEEDS = {
  items: [
    { kind: "profile_review", job: "e2e00001", status: "profile_review", file_name: "acme_vpn.log", at: "2026-11-19T09:00:00+00:00", actionable: true },
    { kind: "awaiting_approval", job: "e2e00002", status: "awaiting_approval", file_name: "acme_fw.log", at: "2026-11-19T08:00:00+00:00", actionable: true },
    { kind: "token_expiring", token_id: "00000000-0000-4000-8000-0000000000aa", name: "ci-runner", expires_at: "2026-11-21T10:00:00+00:00", days_left: 2, actionable: true },
  ],
  count: 3,
};
export const HEALTH = {
  status: "warn",
  checks: [
    { id: "kek_file", status: "ok", detail: "Owner-only regular file.", fix: "" },
    { id: "backup_age", status: "warn", detail: "No backup found.", fix: "Run `make backup`." },
    { id: "ledger_chain", status: "unknown", detail: "Ledger: not verified yet.", fix: "" },
    { id: "splunk_tls_verify", status: "warn", detail: "The engine does not verify the sandbox Splunk certificate (threat model R2).", fix: "Planned: CA bundles per environment (Phase 17)." },
    { id: "local_admins", status: "fail", detail: "0 active local admin(s) for break-glass access.", fix: "Add a second local admin." },
  ],
};
export const ABOUT = { version: "2.0.0a1", commit: "0123abc", migrations: { applied: ["001_init.sql", "009_app_shell.sql"], pending: [] }, licence: "PolyForm Shield License 1.0.0", third_party_notices: "THIRD_PARTY_NOTICES.md", splunk_supported: "10.2 and later" };
export const HISTORY = [
  { id: 12, at: "2026-11-19T09:00:00+00:00", actor: "avery", environment: "", client: "", group: "ui", field: "default_theme", action: "set", old: "system", new: "dark", redacted: false },
  { id: 11, at: "2026-11-18T09:00:00+00:00", actor: "avery", environment: "", client: "", group: "llm", field: "api_key", action: "set", old: null, new: null, redacted: true },
];
export const SEARCH = {
  results: [
    { kind: "run", job: "e2e00001", status: "awaiting_approval", file_name: "acme_vpn.log", sourcetype: "acme:vpn", at: "2026-11-19T09:00:00+00:00" },
    { kind: "addon", app: "TA-parsemaxxing-acme-vpn", sourcetype: "acme:vpn", version: "1.2.0" },
  ],
  truncated: false,
};

/** Mock every shell and settings read; a test overrides what it needs afterwards (later routes win). */
export async function mockShell(page: Page, opts: { needs?: object; setup?: object } = {}) {
  await page.route("**/api/engine/needs-you", (r) => r.fulfill({ json: opts.needs ?? NEEDS }));
  await page.route("**/api/engine/setup/status", (r) => r.fulfill({ json: opts.setup ?? setupStatus() }));
  await page.route("**/api/engine/settings/groups", (r) => r.fulfill({ json: GROUPS }));
  await page.route(/\/api\/engine\/settings\/(auth|llm|run|splunk|ui)(\?.*)?$/, (r: Route) => {
    const g = new URL(r.request().url()).pathname.split("/").pop()!;
    return r.fulfill({ json: VIEWS[g] });
  });
  await page.route("**/api/engine/security/health", (r) => r.fulfill({ json: HEALTH }));
  await page.route("**/api/engine/about", (r) => r.fulfill({ json: ABOUT }));
  await page.route("**/api/engine/settings/history*", (r) => r.fulfill({ json: HISTORY }));
  await page.route("**/api/engine/search*", (r) => r.fulfill({ json: SEARCH }));
  await page.route("**/api/engine/runs", (r) => r.fulfill({ json: [] }));
  await page.route("**/api/engine/tas", (r) => r.fulfill({ json: [] }));
  await page.route("**/api/engine/auth/users", (r) => r.fulfill({ json: [user("admin"), { ...user("viewer"), locked: true }] }));
}

/** /auth/me with session times, relative to now. */
export const meWithTimes = (page: Page, idleInMs: number, absoluteInMs = 12 * 3600_000, role: "admin" | "viewer" = "admin") =>
  page.route("**/api/engine/auth/me", (r) =>
    r.fulfill({
      json: { user: user(role), stage: "full", via: "session", idle_expires_at: new Date(Date.now() + idleInMs).toISOString(), absolute_expires_at: new Date(Date.now() + absoluteInMs).toISOString() },
    }),
  );

/** Press Tab until `target` has focus (a keyboard-only path; fails after 60 presses). */
export async function tabTo(page: Page, target: import("@playwright/test").Locator) {
  for (let i = 0; i < 60; i++) {
    if (await target.evaluate((el) => el === document.activeElement, null, { timeout: 1000 }).catch(() => false)) return;
    await page.keyboard.press("Tab");
  }
  throw new Error("could not reach the control with Tab");
}
