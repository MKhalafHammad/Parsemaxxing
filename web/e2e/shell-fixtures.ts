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
      { name: "llm_slots", secret: false, scopes: ["platform"], env: null, default: 2, schema: { type: "integer", minimum: 1, maximum: 64 } },
      { name: "run_cost_cap_usd", secret: false, scopes: ["platform"], env: null, default: 5, schema: { type: "number", minimum: 0.01, maximum: 10000 } },
      { name: "daily_cost_cap_usd", secret: false, scopes: ["platform"], env: null, default: 50, schema: { type: "number", minimum: 0.01, maximum: 1000000 } },
    ],
  },
  { group: "data_policy", version: 1, fields: [{ name: "hosted_models_allowed", secret: false, scopes: ["platform", "environment", "client"], env: null, default: false, schema: { type: "boolean" } }] },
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
  run: view("run", { max_attempts: { value: 3, source: "environment variable", read_only: true }, daily_token_budget: { value: 2000000 }, llm_slots: { value: 2 }, run_cost_cap_usd: { value: 5 }, daily_cost_cap_usd: { value: 50 } }),
  data_policy: view("data_policy", { hosted_models_allowed: { value: false } }), // fail safe until masking (Phase 21)
  splunk: view("splunk", { host: { value: "splunk.example.com", source: "environment", set_here: true }, port: { value: 8089 }, search_token: secret(true, { source: "environment", set_here: true }), deploy_token: secret(true, { source: "environment", set_here: true }) }, 2, "lab"),
  ui: view("ui", { default_theme: { value: "system" } }),
};

// Phase 16 provider registry. The v1 default row is what the engine shows while the registry is empty.
const probe = (ok: boolean) => ({
  ok, mode: ok ? "json_schema" : null, latency_ms: 420,
  tries: ok ? [{ mode: "json_schema", ok: true, error: null }] : [{ mode: "json_schema", ok: false, error: "BadRequestError 400" }, { mode: "tool_call", ok: false, error: "BadRequestError 400" }, { mode: "json_mode", ok: false, error: "ValidationError" }],
  usage: { input_tokens: 40, output_tokens: 12, cost_usd: 0.0001 },
});
export const provider = (id: string, extra: Record<string, unknown> = {}) => ({
  id, name: id === "default" ? "Default" : `Acme ${id}`, kind: "openai_compatible", preset: null, base_url: "https://llm.example.com/v1", model: "acme-model-1",
  azure_deployment: null, azure_api_version: null, hosting: "hosted", timeout_s: 120, concurrency: 2, context_window: null, max_output_tokens: null,
  price_in_per_mtok: 3, price_out_per_mtok: 15, api_key_set: true, api_key_updated_at: "2026-11-16T10:00:00+00:00", probe: probe(true), used_by: [],
  source: "registry", version: 1, updated_at: "2026-11-16T10:00:00+00:00", problem: null, ...extra,
});
export const PROVIDERS = [
  provider("hosted", { name: "Acme hosted", used_by: ["profiler", "index_time", "extraction", "cim_mapper"] }),
  provider("local", { name: "Acme local", hosting: "on_prem", base_url: "http://llm.example.com:8000/v1", api_key_set: false, api_key_updated_at: null, price_in_per_mtok: 0, price_out_per_mtok: 0 }),
  provider("fresh", { name: "Acme fresh", probe: null }),
  provider("broken", { name: "Acme broken", probe: probe(false) }),
];
export const V1_PROVIDERS = [provider("default", { source: "v1", probe: null, used_by: ["profiler", "index_time", "extraction", "cim_mapper"], version: 0 })];
export const agent = (id: string, extra: Record<string, unknown> = {}) => ({ agent: id, primary: "hosted", fallback: null, version: 1, built: true, blocked_by: [], ...extra });
export const AGENTS = ["profiler", "index_time", "extraction", "cim_mapper"].map((a) => agent(a)).concat(["router", "drift_analyst"].map((a) => agent(a, { primary: null, built: false })));
export const PRESETS = [
  { name: "OpenAI", kind: "openai_compatible", base_url: "https://api.openai.com/v1", hosting: "hosted" },
  { name: "Azure OpenAI", kind: "azure_openai", base_url: "https://<resource>.openai.azure.com", hosting: "hosted" },
  { name: "Ollama", kind: "openai_compatible", base_url: "http://localhost:11434/v1", hosting: "on_prem" },
];
export const USAGE: Record<string, number | boolean> = { tokens_today: 1_700_000, cost_today_usd: 12.5, daily_token_budget: 2_000_000, daily_cost_cap_usd: 50, run_token_ceiling: 200000, run_cost_cap_usd: 5, kill_switch: false, budget_hits_7d: 3 };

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
export async function mockShell(page: Page, opts: { needs?: object; setup?: object; providers?: object[]; agents?: object[]; usage?: object } = {}) {
  await page.route("**/api/engine/needs-you", (r) => r.fulfill({ json: opts.needs ?? NEEDS }));
  await page.route("**/api/engine/setup/status", (r) => r.fulfill({ json: opts.setup ?? setupStatus() }));
  await page.route("**/api/engine/settings/groups", (r) => r.fulfill({ json: GROUPS }));
  await page.route(/\/api\/engine\/settings\/(auth|llm|run|splunk|ui|data_policy)(\?.*)?$/, (r: Route) => {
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
  await page.route("**/api/engine/llm/providers", (r) => (r.request().method() === "GET" ? r.fulfill({ json: { providers: opts.providers ?? PROVIDERS } }) : r.fallback()));
  await page.route("**/api/engine/llm/agents", (r) => r.fulfill({ json: { agents: opts.agents ?? AGENTS } }));
  await page.route("**/api/engine/llm/presets", (r) => r.fulfill({ json: { presets: PRESETS } }));
  await page.route("**/api/engine/llm/usage", (r) => r.fulfill({ json: opts.usage ?? USAGE }));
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
