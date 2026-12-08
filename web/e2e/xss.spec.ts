import type { Page } from "@playwright/test";

import { DIFF_MARKERS, expect, LEDGER, ldapCert, ldapView, mockRun, run, signedInAs, test, user, XSS } from "./fixtures";
import { FW, mockAddons } from "./addons-fixtures";
import { CIM_DETAILS, CIM_ENVS, mockCim, mockCimRun, RUNS, SELECTION } from "./cim-fixtures";
import { agent, CUSTOMERS, env, mockEnvironments, mockShell, node, provider, V1_PROVIDERS, VIEWS } from "./shell-fixtures";

function watchDialogs(page: Page): string[] {
  const dialogs: string[] = [];
  page.on("dialog", (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });
  return dialogs;
}

async function nothingInjected(page: Page, dialogs: string[]) {
  expect(dialogs).toEqual([]);
  expect(await page.locator("main script, main img, dialog script, dialog img").count()).toBe(0);
}

test("log text with script tags renders as plain text everywhere", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await mockRun(page, run("awaiting_approval"), LEDGER);
  await page.goto("/runs/e2e00001");

  // Raw vs parsed: the highlighted value is the literal text, inside a <mark>, and the parsed
  // row shows it too.
  await expect(page.locator("mark", { hasText: "<script>alert(1)</script>" })).toBeVisible();
  await expect(page.getByRole("list", { name: "Parsed fields" })).toContainText(XSS);
  // The activity feed: a guardrail block reason carries the string.
  await expect(page.getByLabel("Run activity")).toContainText(`blocked the proposal: EVAL-action reads ${XSS}`);
  // The tested configuration: a comment row.
  await expect(page.getByRole("region", { name: "default/props.conf" })).toContainText(XSS);

  // Phase view: the failing example, the evidence and the rationale.
  await page.goto("/runs/e2e00001?phase=extraction&attempt=1");
  await expect(page.getByRole("main")).toContainText(`msg=${XSS}`);
  await page.getByText("What the agent sees next").click();
  await expect(page.getByRole("main")).toContainText(`msg is missing: ${XSS}`);
  await page.goto("/runs/e2e00001?phase=extraction&attempt=2");
  await expect(page.getByRole("main")).toContainText(`KV_MODE misses ${XSS}`);
  // Technical detail: the verbatim JSON.
  await page.getByRole("main").getByText("Technical detail").first().click();

  await nothingInjected(page, dialogs);
});

test("the board and profile review render log-derived text as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await page.route("**/api/engine/runs", (r) => r.fulfill({ json: [{ ...run("profile_review"), source_key: XSS }] }));
  await page.route("**/api/engine/runs/e2e00001/events*", (r) => r.fulfill({ json: [] }));
  await page.goto("/runs");
  await expect(page.getByRole("table", { name: "Jobs" })).toContainText("<script>alert(1)</script>");
  await expect(page.getByRole("region", { name: "Needs you" })).toContainText(XSS);

  const body = run("profile_review");
  await mockRun(page, {
    ...body,
    profile: { ...body.profile, timestamp_example: XSS, event_categories: [XSS], fields: [{ name: XSS, coverage: 1 }] },
  });
  await page.goto("/runs/e2e00001");
  await expect(page.getByRole("heading", { name: "Profile review" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Profile review" })).toContainText(XSS);
  await expect(page.getByRole("meter", { name: XSS })).toBeVisible();
  await nothingInjected(page, dialogs);
});

test("a parser update's diff, overrides and old event render as text, with no diff markers", async ({ page }) => {
  const dialogs = watchDialogs(page);
  const base = run("awaiting_approval");
  const oldRaw = `ts=1792483219000 action=accept src=${XSS}`;
  const update = {
    app: "TA-parsemaxxing-acme-fw",
    version_from: "1.0.0",
    version_to: "1.1.0",
    patched: ["cim"],
    // The unified diff stays in the record for the CLI; the UI must never show it.
    diff: { "default/props.conf": `--- production/default/props.conf\n+++ update/default/props.conf\n@@ -1 +1 @@\n+EVAL-src = coalesce(src, "${XSS}")` },
    changes: [
      { file: "props.conf", stanza: "acme:fw", key: "EVAL-src", before: null, after: `coalesce(src, "${XSS}")`, change: "added" },
      { file: "props.conf", stanza: "acme:fw", key: "TIME_FORMAT", before: "%s%3N", after: "%Y-%m-%dT%H:%M:%S", change: "changed" },
      { file: "props.conf", stanza: "acme:fw", key: "EXTRACT-old", before: "x=(?<x>\\d+)", after: null, change: "removed" },
      { file: "props.conf", stanza: "acme:fw", key: "KV_MODE", before: "none", after: "none", change: "unchanged" },
      { file: "app.conf", stanza: "launcher", key: "version", before: "1.0.0", after: "1.1.0", change: "changed" },
    ],
    overrides: [`TIME_FORMAT: Splunk applies '${XSS}' from local/ or another app`],
    notes: ["Search-time changes apply to events already indexed as soon as it is promoted."],
    old_event: { time: 1792483219, raw: oldRaw, fields: {}, highlights: [] },
    rollback: "parsemaxxing rollback TA-parsemaxxing-acme-fw 1.0.0",
  };
  const body = { ...base, form: { update_of: "TA-parsemaxxing-acme-fw" }, record: { ...base.record, report: { ...base.record.report, update } } };
  await mockRun(page, body);
  await page.goto("/runs/e2e00001");

  await expect(page.getByRole("heading", { name: /Parser update: .* 1\.0\.0 → 1\.1\.0/ })).toBeVisible();
  await expect(page.getByRole("alert").filter({ hasText: "Overrides that would hide this fix" })).toContainText(XSS);
  const diff = page.getByRole("region", { name: "Changes against production" });
  await expect(diff).toContainText("2 settings changed, 1 added, 1 removed");
  await expect(diff).toContainText(`coalesce(src, "${XSS}")`);
  await expect(diff).toContainText("1 unchanged setting");
  // Meaning never by colour alone: each changed row carries a word for screen readers.
  await expect(diff.locator(".sr-only", { hasText: "Added" })).toHaveCount(1);
  await expect(diff.locator(".sr-only", { hasText: "Removed" })).toHaveCount(1);
  await expect(diff.locator(".sr-only", { hasText: "Changed, before" })).toHaveCount(2);
  // The old-format event is in the same raw vs parsed view, behind the sample-set switch.
  await page.getByRole("button", { name: "Old format (1.0.0 samples)" }).click();
  await expect(page.getByText(oldRaw)).toBeVisible();

  await page.getByRole("button", { name: "Approve…" }).click();
  await expect(page.getByRole("alertdialog")).toContainText("in place with 1.1.0 (local/ is kept)");
  await nothingInjected(page, dialogs);
});

test("no diff view anywhere shows unified-diff markers", async ({ page }) => {
  await mockRun(page, run("awaiting_approval"), LEDGER);
  for (const url of ["/runs/e2e00001?phase=extraction&attempt=2", "/runs/e2e00001?phase=cim&attempt=2"]) {
    await page.goto(url);
    await expect(page.getByRole("heading", { name: /^Attempt 2/ })).toBeVisible();
    for (const d of await page.getByTestId("settings-diff").all()) {
      expect(await d.innerText(), url).not.toMatch(DIFF_MARKERS);
    }
  }
  // The full page text never shows a unified-diff header either.
  expect(await page.locator("main").innerText()).not.toMatch(/---|\+\+\+|@@/);
});

test("an update recorded before structured changes shows its stored diff as rows, without markers", async ({ page }) => {
  const base = run("awaiting_approval");
  const update = {
    app: "TA-parsemaxxing-acme-fw", version_from: "1.0.0", version_to: "1.1.0", patched: ["index-time"],
    diff: { "default/props.conf": "--- production/default/props.conf\n+++ update/default/props.conf\n@@ -1,4 +1,4 @@\n [acme:fw]\n-TIME_FORMAT = %s%3N\n TIME_PREFIX = ts=\n-MAX_TIMESTAMP_LOOKAHEAD = 20\n+MAX_TIMESTAMP_LOOKAHEAD = 30\n@@ -9,1 +9,2 @@\n+EVAL-src = coalesce(src,src_ip)" },
    overrides: [], notes: [], old_event: null, rollback: "parsemaxxing rollback TA-parsemaxxing-acme-fw 1.0.0",
  };
  await mockRun(page, { ...base, record: { ...base.record, report: { ...base.record.report, update } } });
  await page.goto("/runs/e2e00001?phase=approval");
  const diff = page.getByRole("region", { name: "Changes against production" });
  await expect(diff).toContainText("1 setting changed, 1 added, 1 removed");
  await expect(diff).toContainText("coalesce(src,src_ip)");
  expect(await diff.innerText()).not.toMatch(DIFF_MARKERS);
});

test("a run without a manifest shows the agents' decisions as text and asks for a missing timezone", async ({ page }) => {
  const dialogs = watchDialogs(page);
  const base = run("awaiting_approval");
  const decisions = {
    timestamp: { time_prefix: "ts=", time_format: "%s%3N", tz: "UTC", confirmed_tz: "UTC", first_raw: `ts=1792483219000 action=${XSS}`, first_time: 1792483219 },
    values: [{ cim_field: "action", from: "action", pairs: [{ from: XSS, to: "blocked", count: 3 }, { from: "accept", to: "allowed", count: 7 }] }],
  };
  const report = { ...base.record.report, validation: "mechanical", decisions };
  await mockRun(page, { ...base, form: { validation: "mechanical" }, record: { ...base.record, report } });
  await page.goto("/runs/e2e00001");

  await expect(page.getByText("Checked on every event, with no answer key:")).toBeVisible();
  const section = page.getByRole("region", { name: "Decisions the agents made" });
  await expect(section).toContainText(`ts=1792483219000 action=${XSS}`);
  await expect(section).toContainText("2026-10-20T08:00:19Z");
  await expect(section).toContainText("(confirmed by you)");
  await expect(page.getByRole("list", { name: "action values" })).toContainText(`${XSS} → blocked · 3 events`);
  await nothingInjected(page, dialogs);

  // Paused because the timestamps carry no zone: confirming without one is refused in the UI.
  const review = run("profile_review");
  await mockRun(page, {
    ...review,
    form: { validation: "mechanical" },
    needs_timezone: true,
    profile: { ...review.profile, timezone_in_timestamp: false, timezone_hint: null },
  });
  let posted = false;
  await page.route("**/api/engine/runs/e2e00001/profile", (r) => {
    posted = true;
    return r.fulfill({ json: { job: "e2e00001", status: "queued" } });
  });
  await page.goto("/runs/e2e00001");
  await expect(page.getByText("Which timezone are these timestamps in?")).toBeVisible();
  await page.getByRole("button", { name: "Confirm profile" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Choose the timezone" })).toBeVisible();
  expect(posted).toBe(false);
  await page.getByLabel("Timezone (required)").fill("Asia/Tokyo");
  await page.getByRole("button", { name: "Confirm profile" }).click();
  await expect.poll(() => posted).toBe(true);
});

test("an API error message and request id render as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await page.route("**/api/engine/runs/e2e00001", (r) =>
    r.fulfill({ status: 404, json: { error: { code: "not_found", message: `no run ${XSS}`, request_id: XSS }, detail: "x" } }),
  );
  await page.route("**/api/engine/runs/e2e00001/stream", (r) => r.fulfill({ status: 404, body: "" }));
  await page.goto("/runs/e2e00001");
  await expect(page.getByRole("main").getByRole("alert")).toContainText(`no run ${XSS}`);
  await expect(page.getByRole("main").getByRole("alert")).toContainText(`Request id ${XSS}`);
  await nothingInjected(page, dialogs);
});

test("account, users, tokens and audit strings render as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  const me = user("admin", { display_name: XSS });
  await page.route("**/api/engine/auth/me", (r) => r.fulfill({ json: { user: me, stage: "full", via: "session" } }));
  await page.route("**/api/engine/auth/sessions", (r) =>
    r.fulfill({ json: [{ id: "00000000-0000-4000-8000-0000000000s1", created_at: "x", last_seen_at: XSS, expires_at: "x", ip: XSS, user_agent: XSS, current: false }] }),
  );
  await page.route("**/api/engine/auth/users", (r) => r.fulfill({ json: [user("viewer", { display_name: XSS, username: XSS, source: XSS })] }));
  await page.route("**/api/engine/auth/tokens", (r) =>
    r.fulfill({ json: [{ id: "00000000-0000-4000-8000-0000000000aa", name: XSS, role: "viewer", owner: XSS, created_at: XSS, expires_at: XSS, last_used_at: XSS, status: "active" }] }),
  );
  await page.route("**/api/engine/audit*", (r) =>
    r.fulfill({ json: [{ id: 1, at: XSS, actor: XSS, user_id: null, event: XSS, outcome: XSS, ip: XSS, detail: { reason: XSS } }] }),
  );

  await page.goto("/me/security");
  await expect(page.getByRole("banner")).toContainText(XSS); // the user menu
  await expect(page.getByRole("table", { name: "Active sessions" })).toContainText(XSS);
  await nothingInjected(page, dialogs);
  await page.goto("/settings/users");
  await expect(page.getByRole("table", { name: "Users" })).toContainText(XSS);
  await nothingInjected(page, dialogs);
  await page.goto("/settings/api-tokens");
  await expect(page.getByRole("table", { name: "API tokens" })).toContainText(XSS);
  await page.getByRole("button", { name: `Revoke… ${XSS}` }).click();
  await expect(page.getByRole("alertdialog")).toContainText(`Revoke token "${XSS}"?`);
  await nothingInjected(page, dialogs);
  await page.goto("/settings/audit-log");
  await expect(page.getByRole("table", { name: "Audit log" })).toContainText(JSON.stringify({ reason: XSS }));
  await nothingInjected(page, dialogs);
  expect(await page.locator("header script, header img").count()).toBe(0);
});

test("directory strings (DN, groups, certificates, test details) render as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  const xcert = { ...ldapCert(XSS), issuer: XSS };
  await page.route("**/api/engine/auth/ldap", (r) =>
    r.fulfill({ json: ldapView({ ca_bundle: [xcert], local_admins: [XSS], missing_for_enable: [XSS] }, { bind_dn: XSS, user_search_base: XSS, group_roles: { [XSS]: "admin" } }) }),
  );
  await page.route("**/api/engine/auth/ldap/test-connection", (r) =>
    r.fulfill({ json: { ok: false, servers: [{ url: XSS, ok: false, steps: [{ step: XSS, ok: false, detail: XSS }, { step: "certificate", ok: true, detail: XSS, certificate_info: xcert }] }] } }),
  );
  await page.route("**/api/engine/auth/ldap/test-user-lookup", (r) => r.fulfill({ json: { ok: false, found: 1, dn: XSS, matched_groups: [XSS], role: null, message: XSS } }));
  await page.goto("/settings/authentication");
  await expect(page.getByLabel("Bind DN")).toHaveValue(XSS);
  await expect(page.getByLabel("Group 1 DN")).toHaveValue(XSS);
  await expect(page.getByRole("table", { name: "CA certificates" })).toContainText(XSS);
  await expect(page.locator("#ldap-missing")).toContainText(XSS);
  await page.getByRole("button", { name: "Test connection" }).click();
  await expect(page.getByRole("group", { name: "Server 1 test" })).toContainText(XSS);
  await page.getByLabel("User name to look up").fill(XSS);
  await page.getByRole("button", { name: "Test a user lookup" }).click();
  await expect(page.getByRole("group", { name: "Lookup result" })).toContainText(XSS);
  await page.route("**/api/engine/auth/ldap", (r) => r.fulfill({ status: 422, json: { error: { code: "invalid", message: `Invalid LDAP settings: bind_dn: ${XSS}`, request_id: XSS } } }));
  await page.getByLabel("Bind DN").fill("cn=x,dc=example,dc=com");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByLabel("Bind DN")).toHaveAccessibleDescription(new RegExp(XSS.replace(/[()[\]]/g, "\\$&").slice(0, 20)));
  await nothingInjected(page, dialogs);
});

test("sign-in and MFA errors from the engine render as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await page.route("**/api/engine/setup", (r) => r.fulfill({ json: { needed: false } }));
  await page.route("**/api/engine/auth/login", (r) => r.fulfill({ status: 401, json: { error: { code: "e", message: XSS, request_id: XSS }, detail: XSS } }));
  await page.goto("/login");
  await page.getByLabel("User name").fill(XSS);
  await page.getByLabel("Password", { exact: true }).fill(XSS);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText(XSS);
  await page.route("**/api/engine/auth/mfa/enrol", (r) => r.fulfill({ json: { secret: XSS, otpauth_uri: XSS } }));
  await signedInAs(page, "admin", "enrol");
  await page.goto("/mfa/enrol");
  await expect(page.getByLabel("Setup key")).toHaveText(XSS);
  // Field-level errors (MFA step, setup token) are the engine's text, escaped.
  await page.route("**/api/engine/auth/login/mfa", (r) => r.fulfill({ status: 401, json: { error: { code: "e", message: XSS, request_id: "r" }, detail: XSS } }));
  await page.goto("/login/mfa");
  await page.getByLabel("6-digit code").fill("123456");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.locator("#code-error")).toContainText(XSS);
  await page.route("**/api/engine/setup", (r) =>
    r.request().method() === "GET" ? r.fulfill({ json: { needed: true } }) : r.fulfill({ status: 403, json: { error: { code: "e", message: XSS, request_id: "r" }, detail: XSS } }),
  );
  await page.goto("/setup");
  await page.getByLabel("Setup token").fill(XSS);
  await page.getByLabel("User name").fill("avery");
  await page.getByLabel("Password", { exact: true }).fill("a long enough password");
  await page.getByRole("textbox", { name: "Password again" }).fill("a long enough password");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.locator("#token-error")).toContainText(XSS);
  await nothingInjected(page, dialogs);
});

test("shell and settings strings from the engine render as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await mockShell(page, {
    needs: {
      items: [
        { kind: "profile_review", job: "e2e00001", status: "profile_review", file_name: XSS, at: XSS, actionable: true },
        { kind: "run_failed", job: "e2e00003", status: XSS, file_name: XSS, at: null, actionable: false },
        { kind: "token_expiring", token_id: "t1", name: XSS, expires_at: XSS, days_left: 2, actionable: true },
        { kind: XSS, actionable: true },
      ],
      count: 4,
    },
    setup: { complete: false, items: [{ id: "llm_tested", done: false, blocked: true, optional: false, planned: false, reason: XSS, last_test_at: XSS }, { id: XSS, done: false, blocked: false, optional: false, planned: false, reason: XSS }] },
    providers: V1_PROVIDERS,
  });
  await page.route("**/api/engine/search*", (r) =>
    r.fulfill({ json: { results: [{ kind: "run", job: "e2e00001", status: XSS, file_name: XSS, sourcetype: XSS, at: XSS }, { kind: "addon", app: XSS, sourcetype: XSS, version: XSS }], truncated: false } }),
  );
  await page.route("**/api/engine/security/health", (r) => r.fulfill({ json: { status: "warn", checks: [{ id: XSS, status: "warn", detail: `${XSS} \`${XSS}\``, fix: `Run \`${XSS}\`.`, checked_at: XSS }] } }));
  await page.route("**/api/engine/about", (r) => r.fulfill({ json: { version: XSS, commit: XSS, migrations: { applied: [XSS], pending: [XSS] }, licence: XSS, third_party_notices: XSS, splunk_supported: XSS } }));
  await page.route("**/api/engine/settings/history*", (r) =>
    r.fulfill({ json: [{ id: 1, at: XSS, actor: XSS, environment: XSS, client: "", group: XSS, field: XSS, action: XSS, old: XSS, new: { x: XSS }, redacted: false }] }),
  );
  await page.route(/\/api\/engine\/settings\/run$/, (r) =>
    r.fulfill({ json: { ...VIEWS.run, fields: { max_attempts: { source: "environment variable", read_only: true, secret: false, set_here: false, settable_here: true, value: XSS }, daily_token_budget: { source: XSS, read_only: false, secret: false, set_here: false, settable_here: true, value: 5 } } } }),
  );
  await page.route(/\/api\/engine\/settings\/ui$/, (r) => r.fulfill({ status: 422, json: { error: { code: "e", message: XSS, request_id: XSS } } }));
  await page.route("**/api/engine/settings/llm/test", (r) => r.fulfill({ json: { ok: false, reason: XSS, message: XSS, latency_ms: 1, tokens: null, model: XSS } }));
  await page.route("**/api/engine/settings/splunk/test", (r) =>
    r.fulfill({ json: { ok: false, tokens: { search: { ok: false, reason: XSS, message: XSS, latency_ms: 1 }, deploy: { ok: true, reason: null, message: XSS, latency_ms: 1 } }, version: XSS, version_supported: false, cim_installed: null, tls_verify: false, host: XSS, port: 1 } }),
  );
  await page.route("**/api/engine/settings/import/plan", (r) => r.fulfill({ json: { changes: [{ group: XSS, field: XSS, old: XSS, new: { v: XSS } }], plan: XSS } }));

  await page.goto("/");
  await expect(page.getByRole("region", { name: "Needs you (4)" })).toContainText(XSS);
  await expect(page.getByRole("list", { name: "Setup checklist" })).toContainText(XSS);
  await page.getByRole("button", { name: "Needs you, 4 items" }).click();
  await expect(page.getByRole("banner")).toContainText(XSS);
  await nothingInjected(page, dialogs);
  await page.getByRole("combobox", { name: "Search runs and add-ons" }).fill("x");
  await expect(page.getByRole("listbox", { name: "Search results" })).toContainText(XSS);
  await page.goto("/search?q=x");
  await expect(page.getByRole("main")).toContainText(XSS);
  await nothingInjected(page, dialogs);
  await page.goto("/settings/security-health");
  await expect(page.getByRole("list", { name: "Checks" })).toContainText(XSS);
  await page.goto("/settings/about");
  await expect(page.getByRole("main")).toContainText(XSS);
  await page.goto("/settings/history");
  await expect(page.getByRole("table", { name: "Settings history" })).toContainText(XSS);
  await nothingInjected(page, dialogs);
  await page.goto("/settings/general");
  await expect(page.getByRole("form", { name: "Runs settings" })).toContainText(XSS);
  await expect(page.getByRole("main").getByRole("alert").first()).toContainText(XSS);
  await page.getByLabel("Settings file to import").setInputFiles({ name: "s.json", mimeType: "application/json", buffer: Buffer.from("{}") });
  await expect(page.getByRole("table", { name: "Import changes" })).toContainText(XSS);
  await nothingInjected(page, dialogs);
  await page.goto("/settings/llm");
  await page.getByRole("button", { name: "Test" }).click();
  await expect(page.getByRole("group", { name: "LLM test result" })).toContainText(XSS);
  await page.goto("/settings/sandbox");
  await page.getByRole("button", { name: "Test" }).click();
  await expect(page.getByRole("group", { name: "Sandbox test result" })).toContainText(XSS);
  await nothingInjected(page, dialogs);
  expect(await page.locator("header script, header img, nav script, nav img").count()).toBe(0);
});

test("LLM providers, agents and budgets: engine strings render as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  const probe = { ok: false, mode: XSS, latency_ms: 1, tries: [{ mode: XSS, ok: false, error: XSS }], usage: { input_tokens: 1, output_tokens: 1, cost_usd: 0 } };
  await mockShell(page, {
    providers: [provider("x", { name: XSS, preset: XSS, model: XSS, probe, used_by: [XSS] })],
    agents: [agent("extraction", { primary: "x", blocked_by: [{ environment: XSS, client: XSS, provider: XSS }] })],
  });
  await page.route("**/api/engine/llm/providers/x/test", (r) => r.fulfill({ json: probe }));
  await page.goto("/settings/llm");
  await expect(page.getByRole("table", { name: "Providers" })).toContainText(XSS);
  await expect(page.getByRole("table", { name: "Agents" })).toContainText(XSS);
  await page.getByRole("button", { name: /^Test / }).click();
  await expect(page.getByRole("group", { name: /^Test result/ })).toContainText(XSS);
  await page.getByRole("button", { name: /^Edit…/ }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.getByRole("dialog").getByRole("button", { name: "Close" }).click();
  await nothingInjected(page, dialogs);
  await page.goto("/settings/budgets");
  await expect(page.getByRole("table", { name: "Calls at once per provider" })).toContainText(XSS);
  await nothingInjected(page, dialogs);
});

test("environment, customer, node and test strings from the engine render as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  const hostile = env("xss-env", {
    name: XSS, model: "msp_shared", customer_id: null, customers: ["globex"], problems: [XSS, XSS, XSS], splunk_version: XSS, cim_version: XSS, index_pattern: `${XSS}<client>`,
  });
  const nodes = [node("1", XSS, ["heavy_forwarder", "deployment_server"], { serves: ["heavy_forwarders"], customer_id: "globex", splunk_version: XSS, last_check: { ok: false, steps: [{ name: XSS, ok: false, detail: XSS, fix: XSS }] } })];
  await mockShell(page);
  await mockEnvironments(page, { environments: [hostile], details: { "xss-env": { ...hostile, nodes, linked: [XSS] } } });
  await page.route("**/api/engine/customers", (r) => r.fulfill({ json: { customers: [{ ...CUSTOMERS[0], name: XSS }] } }));
  await page.route(/\/api\/engine\/environments\/xss-env\/role-script/, (r) => r.fulfill({ json: { script: XSS, warning: XSS } }));
  await page.route(/\/api\/engine\/environments\/xss-env\/indexes/, (r) => r.fulfill({ json: { allowlist: [XSS], exceptions: [XSS] } }));
  await page.route("**/api/engine/environments/xss-env/discover", (r) => r.fulfill({ json: { proposals: [{ host: XSS, management_url: XSS, roles: ["search_head"], source: XSS }] } }));
  await page.route("**/api/engine/environments/xss-env/test", (r) => r.fulfill({ status: 422, json: { error: { code: "e", message: XSS, request_id: XSS } } }));

  await page.goto("/environments");
  await expect(page.locator("main")).toContainText(XSS);
  await page.getByRole("button", { name: /Test connection/ }).click();
  await expect(page.locator("main").getByRole("alert")).toContainText(XSS);
  await nothingInjected(page, dialogs);
  await page.goto("/environments/customers");
  await expect(page.getByRole("table", { name: "Customers" })).toContainText(XSS);
  for (const tab of ["overview", "connection", "credentials", "clients", "history"]) {
    await page.goto(`/environments/xss-env/${tab}`);
    await expect(page.getByRole("tabpanel")).toContainText(XSS);
    await nothingInjected(page, dialogs);
  }
  await page.goto("/environments/xss-env/connection");
  await page.getByRole("button", { name: /^Details for/ }).click();
  await expect(page.getByRole("dialog")).toContainText(`Fix: ${XSS}`);
  await page.getByRole("dialog").getByRole("button", { name: "Close" }).click();
  await page.getByRole("button", { name: "Re-discover" }).click();
  await page.getByLabel("Search head URL").fill("https://sh1.example.com:8089");
  await page.getByLabel("Read token (parsemaxxing_read)").fill("example-not-real");
  await page.getByRole("button", { name: "Discover nodes" }).click();
  await expect(page.getByRole("dialog")).toContainText(`Found through: ${XSS}`);
  await nothingInjected(page, dialogs);
  await page.goto("/environments/xss-env/credentials");
  await page.getByRole("button", { name: "Show the Splunk role script" }).click();
  await expect(page.getByRole("region", { name: "Splunk role script" })).toHaveText(XSS);
  await expect(page.getByRole("tabpanel")).toContainText(`Warning: ${XSS}`);
  await nothingInjected(page, dialogs);
  expect(await page.locator("header script, header img, nav script, nav img").count()).toBe(0);
});

test("add-on strings, file contents and compare rows render as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await mockShell(page);
  await mockAddons(page, { xss: XSS });
  await page.goto("/addons");
  await expect(page.getByRole("main")).toContainText(XSS); // vendor
  await nothingInjected(page, dialogs);
  await page.goto(`/addons/${FW}`);
  await expect(page.getByRole("list", { name: `Versions of ${FW}, newest first` })).toContainText(`1.1.0 deprecated by ${XSS}: ${XSS}`);
  await nothingInjected(page, dialogs);
  await page.goto(`/addons/${FW}/versions/1.1.0`);
  await expect(page.getByRole("status").filter({ hasText: "1.1.0 is deprecated." })).toContainText(XSS);
  await nothingInjected(page, dialogs);
  await page.goto(`/addons/${FW}/versions/1.4.0?tab=changelog`);
  await expect(page.getByRole("tabpanel")).toContainText(XSS);
  await page.goto(`/addons/${FW}/versions/1.4.0`);
  await expect(page.getByRole("tabpanel")).toContainText(`Not stored: ${XSS}`);
  await page.goto(`/addons/${FW}/versions/1.4.0?file=default/props.conf`);
  await expect(page.getByRole("region", { name: /^default\/props\.conf, / })).toContainText(XSS);
  await page.goto(`/addons/${FW}/versions/1.2.0?file=README.txt`);
  await expect(page.getByRole("region", { name: /^README\.txt, / })).toContainText("<script>alert(1)</script>");
  await nothingInjected(page, dialogs);
  await page.goto(`/addons/${FW}/compare?from=1.2.0&to=1.4.0&file=default/props.conf`);
  await expect(page.getByRole("table", { name: "Settings changed in default/props.conf" })).toContainText(XSS);
  await expect(page.getByRole("region", { name: /side by side$/ })).toContainText(XSS);
  expect(await page.getByRole("main").innerText()).not.toMatch(DIFF_MARKERS);
  // A file path from the URL that is not in the list is named as text, and never requested.
  await page.goto(`/addons/${FW}/versions/1.3.0?file=${encodeURIComponent(XSS)}`);
  await expect(page.getByText(`${XSS} isn't a file in ${FW} 1.3.0.`)).toBeVisible();
  await nothingInjected(page, dialogs);
});

test("CIM, spec bundle, format check and data model strings render as text", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await mockShell(page);
  await mockEnvironments(page, { environments: CIM_ENVS, details: CIM_DETAILS });
  const m = await mockCim(page);
  // Markup in every engine string these screens show.
  const g = m.cims["globex-prod"] as { local_changes: { models: { differences: string[] }[] }; read_error: string | null };
  g.local_changes.models[0]!.differences = [`Field action: expected values add ${XSS}`];
  g.read_error = XSS;
  await page.route("**/api/engine/cim/library", (r) =>
    r.request().method() === "POST"
      ? r.fulfill({ status: 422, json: { error: { code: "invalid_request", message: XSS, request_id: "r1", reason: "unsafe_path", member: XSS }, detail: XSS } })
      : r.fallback(),
  );
  await page.goto("/environments/globex-prod/cim");
  await page.getByRole("button", { name: /Show differences/ }).click();
  await expect(page.getByRole("region", { name: "Differences in Authentication" })).toContainText(XSS);
  await expect(page.getByRole("tabpanel")).toContainText(XSS);
  await page.goto("/environments/cim-library");
  await page.getByRole("button", { name: "Upload Splunk_SA_CIM…", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Upload Splunk_SA_CIM" });
  await dialog.getByLabel("Package file").setInputFiles({ name: "x.tgz", mimeType: "application/gzip", buffer: Buffer.from("x") });
  await dialog.getByRole("button", { name: "Upload" }).click();
  await expect(dialog.getByRole("alert")).toContainText(XSS);
  await nothingInjected(page, dialogs);

  const sel = structuredClone(SELECTION) as typeof SELECTION;
  sel.categories[0]!.rejected[0]!.reason = XSS;
  sel.categories[0]!.unmapped[0]!.value = XSS;
  sel.categories[0]!.models[0]!.evidence = [XSS];
  sel.categories[2]!.no_fit_reason = XSS;
  sel.reselected = { evidence: XSS };
  const body = structuredClone(RUNS["3f9a21c0"]) as { record: { report: { decisions: { cim_selection: unknown } } } };
  body.record.report.decisions.cim_selection = sel;
  await mockCimRun(page, "3f9a21c0", body);
  await page.goto("/runs/3f9a21c0?phase=approval");
  const section = page.getByRole("region", { name: "Data model selection" });
  await section.getByRole("button", { name: "Show fit evidence" }).first().click();
  await section.getByRole("button", { name: "Show why" }).click();
  await expect(section).toContainText(XSS);
  await nothingInjected(page, dialogs);

  const review = structuredClone(RUNS["5b7e0d14"]) as { format_hint: { evidence: string[] }; format_disagreement: string };
  review.format_hint.evidence = [XSS];
  review.format_disagreement = XSS;
  await mockCimRun(page, "5b7e0d14", review);
  await page.goto("/runs/5b7e0d14");
  await expect(page.getByRole("region", { name: "Format check" })).toContainText(XSS);
  await nothingInjected(page, dialogs);
});
