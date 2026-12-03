import type { Page, Route } from "@playwright/test";

import { expect, signedInAs, test, user } from "./fixtures";
import { GROUPS, HEALTH, mockShell, secret, setupStatus, tabTo, V1_PROVIDERS, VIEWS } from "./shell-fixtures";

const err = (status: number, message: string, headers: Record<string, string> = {}) => ({ status, headers, json: { error: { code: "e", message, request_id: "rid-1" }, detail: message } });

/** Record PUT /settings/<group> bodies; answer with `reply` (default: the same view, version + 1). */
function recordPut(page: Page, group: string, reply?: (body: Record<string, unknown>) => object) {
  const bodies: Record<string, unknown>[] = [];
  void page.route((url) => url.pathname === `/api/engine/settings/${group}`, (r: Route) => {
    if (r.request().method() !== "PUT") return r.fallback();
    const body = JSON.parse(r.request().postData() ?? "{}");
    bodies.push(body);
    return r.fulfill(reply ? (reply(body) as never) : { json: { ...VIEWS[group], version: VIEWS[group]!.version + 1 } });
  });
  return bodies;
}

test("General: each group from its schema, with source badges; env-managed is read-only; save per section", async ({ page }) => {
  await mockShell(page);
  const puts = recordPut(page, "ui");
  await page.goto("/settings/general");
  await expect(page.getByRole("heading", { name: "General", level: 1 })).toBeVisible();
  await expect(page.getByText("Platform setting: applies to every environment.")).toBeVisible();
  for (const name of ["Appearance", "Sign-in and sessions", "Runs"]) await expect(page.getByRole("heading", { name, level: 2 })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Provider" })).toHaveCount(0); // LLM has its own page
  const runs = page.getByRole("form", { name: "Runs settings" });
  await expect(runs).toContainText("Managed by environment variable");
  await expect(runs).toContainText("PARSEMAXXING_MAX_ATTEMPTS");
  await expect(runs.getByLabel("Attempts per stage")).toHaveCount(0); // a bootstrap setting has no input
  await expect(runs.getByLabel("Daily token cap across providers")).toHaveCount(0); // on Budgets

  const look = page.getByRole("form", { name: "Appearance settings" });
  await expect(look.getByRole("button", { name: "Save" })).toBeDisabled();
  await look.getByLabel("Default theme").selectOption("dark");
  await expect(look).toContainText("You have unsaved changes.");
  await look.getByRole("button", { name: "Discard changes" }).click();
  await expect(look.getByLabel("Default theme")).toHaveValue("system");
  await look.getByLabel("Default theme").selectOption("dark");
  await look.getByRole("button", { name: "Save" }).click();
  await expect(look.getByRole("status")).toHaveText("Saved. Running runs keep the settings they started with.");
  expect(puts).toEqual([{ values: { default_theme: "dark" }, unset: [], expected_version: 1 }]);
  await expect(page.getByRole("link", { name: "History of these settings" }).first()).toHaveAttribute("href", /\/settings\/history\?group=/);
});

test("General: the sign-in group asks for your password; a stale version offers Reload", async ({ page }) => {
  await mockShell(page);
  let n = 0;
  const puts = recordPut(page, "auth", () => (++n === 1 ? err(403, "Your password is not correct.") : n === 2 ? { json: VIEWS.auth } : err(409, "These settings changed meanwhile. Reload and try again.")));
  await page.goto("/settings/general");
  const auth = page.getByRole("form", { name: "Sign-in and sessions settings" });
  await auth.getByLabel("Idle timeout (minutes)").fill("15");
  await auth.getByRole("button", { name: "Save" }).click();
  const dlg = page.getByRole("dialog", { name: "Confirm with your password" });
  await dlg.getByLabel("Your password", { exact: true }).fill("wrong one");
  await dlg.getByRole("button", { name: "Save" }).click();
  await expect(dlg.getByLabel("Your password", { exact: true })).toHaveAccessibleDescription(/Your password is not correct/);
  await dlg.getByLabel("Your password", { exact: true }).fill("correct horse battery");
  await dlg.getByRole("button", { name: "Save" }).click();
  await expect(auth.getByRole("status")).toContainText("Saved.");
  expect(puts[1]).toEqual({ values: { idle_timeout_minutes: 15 }, unset: [], expected_version: 1, current_password: "correct horse battery" });

  await auth.getByLabel("Idle timeout (minutes)").fill("20");
  await auth.getByRole("button", { name: "Save" }).click();
  await page.getByRole("dialog", { name: "Confirm with your password" }).getByLabel("Your password", { exact: true }).fill("correct horse battery");
  await page.getByRole("dialog", { name: "Confirm with your password" }).getByRole("button", { name: "Save" }).click();
  await expect(auth.getByRole("alert")).toContainText("These settings changed meanwhile.");
  await expect(auth.getByRole("button", { name: "Reload" })).toBeVisible();
});

test("General: a viewer sees values and sources, no inputs, Save disabled Admin only", async ({ page }) => {
  await mockShell(page);
  await signedInAs(page, "viewer");
  let writes = 0;
  page.on("request", (r) => r.method() !== "GET" && r.url().includes("/settings/") && writes++);
  await page.goto("/settings/general");
  const look = page.getByRole("form", { name: "Appearance settings" });
  await expect(look).toContainText("Default theme");
  await expect(look.getByRole("combobox")).toHaveCount(0);
  const save = look.getByRole("button", { name: "Save" });
  await expect(save).toHaveAttribute("aria-disabled", "true");
  await expect(save).toHaveAccessibleDescription("Admin only");
  await save.click({ force: true });
  const dl = page.getByRole("button", { name: "Download export" });
  await expect(dl).toHaveAccessibleDescription("Admin only");
  await dl.click({ force: true });
  expect(writes).toBe(0);
});

test("LLM provider: the key is write-only; a new base URL needs the key again; errors land on fields; Test", async ({ page }) => {
  await mockShell(page, { providers: V1_PROVIDERS });
  const puts = recordPut(page, "llm", (b) => (b.values as Record<string, unknown>).model === "bad" ? err(422, "invalid llm settings at platform: ['model']") : { json: VIEWS.llm });
  let tested = 0;
  await page.route("**/api/engine/settings/llm/test", (r) => (tested++, r.fulfill({ json: { ok: true, reason: null, message: "The provider answered.", latency_ms: 420, tokens: 12, model: "muse-spark" } })));
  await page.goto("/settings/llm");
  const form = page.getByRole("form", { name: "Default provider settings" });
  const key = form.getByRole("group", { name: "API key setting" });
  await expect(key).toContainText("Set, updated");
  await expect(form.getByLabel("New api key")).toHaveCount(0); // no input until Change…
  expect(await page.content()).not.toContain("type=\"password\" value");

  await form.getByLabel("Base URL").fill("https://llm2.example.com/v1");
  await expect(key).toContainText("(required again)");
  await expect(form.getByRole("button", { name: "Test" })).toHaveAccessibleDescription("Save your changes, then test.");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(form.getByLabel("New api key")).toHaveAccessibleDescription(/Enter the api key again/);
  expect(puts).toEqual([]);
  await form.getByLabel("New api key").fill("sk-example-not-real");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(form.getByRole("status")).toContainText("Saved.");
  expect(puts[0]).toEqual({ values: { base_url: "https://llm2.example.com/v1", api_key: "sk-example-not-real" }, unset: [], expected_version: 4 });
  await expect(form.getByLabel("New api key")).toHaveCount(0); // the typed key left with the save
  expect(await page.content()).not.toContain("sk-example-not-real");

  await form.getByLabel("Model").fill("bad");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(form.getByLabel("Model")).toHaveAccessibleDescription(/\['model'\]/);
  await form.getByRole("button", { name: "Discard changes" }).click();

  await form.getByRole("button", { name: "Test" }).click();
  const result = page.getByRole("group", { name: "LLM test result" });
  await expect(result).toContainText("Test passed");
  await expect(result).toContainText("420 ms");
  expect(tested).toBe(1);
});

test("LLM provider: with the key from a variable the base URL can't change here", async ({ page }) => {
  await mockShell(page, { providers: V1_PROVIDERS });
  await page.route(/\/api\/engine\/settings\/llm$/, (r) =>
    r.fulfill({ json: { ...VIEWS.llm, fields: { ...VIEWS.llm!.fields, api_key: { ...secret(true), source: "environment variable", read_only: true, set_here: false, settable_here: true } } } }),
  );
  await page.goto("/settings/llm");
  const form = page.getByRole("form", { name: "Default provider settings" });
  await expect(form.getByLabel("Base URL")).toHaveCount(0);
  await expect(form).toContainText("comes from environment variable LLM_API_KEY");
});

test("Sandbox Splunk: lab scope, both tokens again for a new host, Test with the TLS warning", async ({ page }) => {
  await mockShell(page);
  const puts = recordPut(page, "splunk");
  await page.route("**/api/engine/settings/splunk/test", (r) =>
    r.fulfill({ json: { ok: true, tokens: { search: { ok: true, reason: null, message: "Connected.", latency_ms: 30 }, deploy: { ok: false, reason: "auth", message: "Splunk refused the token.", latency_ms: 25 } }, version: "10.2.1", version_supported: true, cim_installed: false, tls_verify: false, host: "splunk.example.com", port: 8089 } }),
  );
  await page.goto("/settings/sandbox");
  await expect(page.getByText("Environment setting: lab (sandbox).")).toBeVisible();
  const form = page.getByRole("form", { name: "Connection settings" });
  await form.getByLabel("Host").fill("splunk2.example.com");
  await form.getByLabel("New search token").fill("tok-search-example");
  await form.getByLabel("New deploy token").fill("tok-deploy-example");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(form.getByRole("status")).toContainText("Saved.");
  expect(puts[0]).toEqual({ values: { host: "splunk2.example.com", search_token: "tok-search-example", deploy_token: "tok-deploy-example" }, unset: [], expected_version: 2, environment: "lab" });
  await form.getByRole("button", { name: "Test" }).click();
  const result = page.getByRole("group", { name: "Sandbox test result" });
  await expect(result).toContainText("Warning: TLS certificate not verified.");
  await expect(result).toContainText("Splunk refused the token.");
  await expect(result).toContainText("Splunk Enterprise 10.2.1: supported");
  await expect(result).toContainText("Not installed");
});

for (const role of ["admin", "viewer"] as const) {
  test(`LLM and sandbox pages as ${role}: Test is admin only`, async ({ page }) => {
    await mockShell(page, { providers: V1_PROVIDERS });
    await signedInAs(page, role);
    for (const path of ["/settings/llm", "/settings/sandbox"]) {
      await page.goto(path);
      const test = page.getByRole("button", { name: "Test" });
      if (role === "viewer") {
        await expect(test).toHaveAccessibleDescription("Admin only");
        await expect(page.getByRole("button", { name: /^Change…/ })).toHaveCount(0);
      } else {
        await expect(test).not.toHaveAttribute("aria-disabled", "true");
        await expect(page.getByRole("button", { name: /^Change…/ }).first()).toBeVisible();
      }
    }
  });
}

test("Users: Locked badge, Unlock and Reset MFA with confirmations; not your own MFA", async ({ page }) => {
  await mockShell(page);
  const posts: string[] = [];
  await page.route(/\/api\/engine\/auth\/users\/[0-9a-f-]+\/(unlock|mfa\/reset)$/, (r) => {
    posts.push(new URL(r.request().url()).pathname.split("/users/")[1]!);
    return r.fulfill({ json: { ...user("viewer"), locked: false } });
  });
  await page.route("**/api/engine/auth/users", (r) => r.fulfill({ json: [user("admin"), { ...user("viewer"), mfa: true, locked: true }] }));
  await page.goto("/settings/users");
  const table = page.getByRole("table", { name: "Users" });
  await expect(table.getByRole("row", { name: /riley/ })).toContainText("Locked");
  await page.getByRole("button", { name: "Unlock… riley" }).click();
  const dlg = page.getByRole("alertdialog", { name: "Unlock Riley Viewer?" });
  await expect(dlg).toContainText("Clears the lockout");
  await expect(dlg.getByRole("button", { name: "Cancel" })).toBeFocused();
  await dlg.getByRole("button", { name: "Unlock user" }).click();
  await expect(page.getByRole("status")).toContainText("Unlocked riley.");

  await page.getByRole("button", { name: "Reset MFA… riley" }).click();
  const reset = page.getByRole("alertdialog", { name: "Reset MFA for Riley Viewer?" });
  await expect(reset).toContainText("Their API tokens keep working.");
  await reset.getByRole("button", { name: "Reset MFA" }).click();
  await expect(page.getByRole("status")).toContainText("Reset MFA for riley.");
  expect(posts).toEqual(["00000000-0000-4000-8000-000000000002/unlock", "00000000-0000-4000-8000-000000000002/mfa/reset"]);

  const own = page.getByRole("button", { name: "Reset MFA… avery" });
  await expect(own).toHaveAccessibleDescription("Change your own MFA in Account security.");
  await own.click({ force: true });
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
});

test("Security health: each check with an icon and a word, fixes as text, Verify now (admin)", async ({ page }) => {
  await mockShell(page);
  let verified = 0;
  await page.route("**/api/engine/security/health/verify", (r) =>
    ++verified === 1
      ? r.fulfill({ json: { ...HEALTH, checks: HEALTH.checks.map((c) => (c.id === "ledger_chain" ? { ...c, status: "ok", detail: "Ledger: 40 rows verified.", checked_at: "2026-11-19T10:00:00+00:00" } : c)) } })
      : r.fulfill(err(429, "Too many integrity checks.", { "Retry-After": "40" })),
  );
  await page.goto("/settings/security-health");
  const checks = page.getByRole("list", { name: "Checks" });
  await expect(checks.getByRole("listitem").first()).toContainText("Failed"); // worst first
  await expect(checks).toContainText("Break-glass local admins");
  await expect(checks.getByRole("listitem").filter({ hasText: "Newest backup" })).toContainText("Warning");
  await expect(checks.locator("code", { hasText: "make backup" })).toBeVisible();
  await expect(checks.getByRole("listitem").filter({ hasText: "Ledger integrity" })).toContainText("Unknown");
  await page.getByRole("button", { name: "Verify integrity now" }).click();
  await expect(checks.getByRole("listitem").filter({ hasText: "Ledger integrity" })).toContainText("Ledger: 40 rows verified.");
  await page.getByRole("button", { name: "Verify integrity now" }).click();
  await expect(page.getByRole("main").getByRole("alert").filter({ hasText: "Too many integrity checks." })).toContainText("Try again in 40 s.");
});

test("Security health as a viewer: the engine is not asked; Verify now is Admin only", async ({ page }) => {
  await mockShell(page);
  await signedInAs(page, "viewer");
  let asked = 0;
  await page.route("**/api/engine/security/health", (r) => (asked++, r.fulfill({ status: 403, json: {} })));
  await page.goto("/settings/security-health");
  await expect(page.getByText("Only admins can see Security health.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Verify integrity now" })).toHaveAccessibleDescription("Admin only");
  expect(asked).toBe(0);
});

test("About and Settings history", async ({ page }) => {
  await mockShell(page);
  await page.goto("/settings/about");
  await expect(page.getByText("Agents propose · code acts · Splunk judges · you approve.")).toBeVisible();
  await expect(page.getByRole("main")).toContainText("PolyForm Shield License 1.0.0");
  await expect(page.getByRole("main")).toContainText("2 applied, none pending");
  let asked = "";
  await page.route("**/api/engine/settings/history*", (r) => {
    asked = new URL(r.request().url()).search;
    return r.fulfill({ json: [{ id: 12, at: "2026-11-19T09:00:00+00:00", actor: "avery", environment: "", client: "", group: "ui", field: "default_theme", action: "set", old: "system", new: "dark", redacted: false }, { id: 11, at: "2026-11-18T09:00:00+00:00", actor: "avery", environment: "lab", client: "", group: "llm", field: "api_key", action: "set", old: null, new: null, redacted: true }] });
  });
  await page.goto("/settings/history?group=ui");
  const t = page.getByRole("table", { name: "Settings history" });
  await expect(t).toContainText("Default theme");
  await expect(t).toContainText("Secret changed (value not shown)");
  expect(asked).toContain("group=ui");
  await expect(page.getByLabel("Group")).toHaveValue("ui");
});

test("import: plan, review the rows, apply with the plan hash; a changed diff is refused", async ({ page }) => {
  await mockShell(page);
  const PLAN = "b".repeat(64);
  const doc = { format: "parsemaxxing-settings/1", groups: { ui: { version: 1, values: { default_theme: "dark" } }, auth: { version: 1, values: { idle_timeout_minutes: 20 } } } };
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/engine/settings/import/plan", (r) => {
    expect(JSON.parse(r.request().postData() ?? "{}")).toEqual({ doc });
    return r.fulfill({ json: { changes: [{ group: "ui", field: "default_theme", old: "system", new: "dark" }, { group: "auth", field: "idle_timeout_minutes", old: 30, new: 20 }], plan: PLAN } });
  });
  await page.route("**/api/engine/settings/import/apply", (r) => {
    sent.push(JSON.parse(r.request().postData() ?? "{}"));
    return sent.length === 1 ? r.fulfill(err(409, "The settings changed since the diff. Review it again.")) : r.fulfill({ json: { applied: 2, changes: [] } });
  });
  await page.goto("/settings/general");
  await page.getByLabel("Settings file to import").setInputFiles({ name: "s.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(doc)) });
  const rows = page.getByRole("table", { name: "Import changes" });
  await expect(rows).toContainText("ui.default_theme");
  await expect(rows).toContainText("system");
  expect(await rows.innerText()).not.toMatch(/(^|\n)\s*[+-]|@@|---|\+\+\+/);
  expect(sent).toEqual([]); // nothing applied before Apply changes
  await page.getByRole("button", { name: "Apply changes…" }).click();
  const dlg = page.getByRole("alertdialog", { name: "Apply 2 setting changes?" });
  await dlg.getByLabel("Your password", { exact: true }).fill("correct horse battery");
  await dlg.getByRole("button", { name: "Apply changes" }).click();
  await expect(dlg.getByRole("alert")).toContainText("Review it again.");
  await dlg.getByRole("button", { name: "Apply changes" }).click();
  await expect(page.getByRole("main").getByRole("status").filter({ hasText: "Applied 2 changes." })).toBeVisible();
  expect(sent[1]).toEqual({ doc, plan: PLAN, current_password: "correct horse battery" });

  await page.route("**/api/engine/settings/import/plan", (r) => r.fulfill(err(422, "an import never changes llm.base_url")));
  await page.getByLabel("Settings file to import").setInputFiles({ name: "t.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(doc)) });
  await expect(page.getByRole("main").getByRole("alert")).toContainText("an import never changes llm.base_url");
  await page.getByLabel("Settings file to import").setInputFiles({ name: "u.json", mimeType: "application/json", buffer: Buffer.from("not json") });
  await expect(page.getByRole("main").getByRole("alert")).toContainText("This file is not JSON.");
});

// --- the first-run wizard ---------------------------------------------------------------------

/** A small engine: settings saved and tested change the checklist. */
function wizardEngine(page: Page) {
  const s = { llm: false, llmTested: false, splunk: false, splunkTested: false, kek: false };
  const posts: string[] = [];
  const llm = () => ({ ...VIEWS.llm, version: s.llm ? 1 : 0, fields: { ...VIEWS.llm!.fields, base_url: { ...VIEWS.llm!.fields.base_url!, value: s.llm ? "https://llm.example.com/v1" : null, set_here: s.llm }, model: { ...VIEWS.llm!.fields.model!, value: s.llm ? "muse-spark" : null, set_here: s.llm }, api_key: { ...VIEWS.llm!.fields.api_key!, value: { set: s.llm, updated_at: null }, set_here: s.llm } } });
  const splunk = () => ({ ...VIEWS.splunk, version: s.splunk ? 1 : 0, fields: { ...VIEWS.splunk!.fields, host: { ...VIEWS.splunk!.fields.host!, value: s.splunk ? "splunk.example.com" : null }, search_token: { ...VIEWS.splunk!.fields.search_token!, value: { set: s.splunk, updated_at: null } }, deploy_token: { ...VIEWS.splunk!.fields.deploy_token!, value: { set: s.splunk, updated_at: null } } } });
  void page.route("**/api/engine/setup/status", (r) =>
    r.fulfill({ json: setupStatus({ llm_configured: s.llm, llm_tested: s.llmTested, splunk_configured: s.splunk, splunk_tested: s.splunkTested, kek_backup_acknowledged: s.kek }) }),
  );
  void page.route(/\/api\/engine\/settings\/(llm|splunk)(\?.*)?$/, (r) => {
    const g = new URL(r.request().url()).pathname.endsWith("llm") ? "llm" : "splunk";
    if (r.request().method() === "PUT") {
      posts.push(`PUT ${g} ${r.request().postData()}`);
      const b = JSON.parse(r.request().postData() ?? "{}");
      if (g === "llm" && b.values.base_url === "not a url") return r.fulfill(err(422, "invalid llm settings at platform: ['base_url']"));
      s[g] = true;
    }
    return r.fulfill({ json: g === "llm" ? llm() : splunk() });
  });
  void page.route("**/api/engine/settings/llm/test", (r) => ((s.llmTested = true), r.fulfill({ json: { ok: true, reason: null, message: "The provider answered.", latency_ms: 300, tokens: 9, model: "muse-spark" } })));
  void page.route("**/api/engine/settings/splunk/test", (r) =>
    ((s.splunkTested = true), r.fulfill({ json: { ok: true, tokens: { search: { ok: true, reason: null, message: "Connected.", latency_ms: 20 }, deploy: { ok: true, reason: null, message: "Connected.", latency_ms: 21 } }, version: "10.2.0", version_supported: true, cim_installed: true, tls_verify: false, host: "splunk.example.com", port: 8089 } })),
  );
  void page.route("**/api/engine/setup/kek-backup-acknowledged", (r) => ((s.kek = true), posts.push("POST kek"), r.fulfill({ json: setupStatus() })));
  return { s, posts };
}

test("the setup wizard, keyboard only: provider, sandbox, KEK backup, production later, finish", async ({ page }) => {
  await mockShell(page);
  const { posts } = wizardEngine(page);
  await page.goto("/setup/continue");
  await expect(page.getByRole("heading", { name: "LLM provider", level: 2 })).toBeFocused();
  await expect(page.getByRole("navigation", { name: "Setup steps" })).toContainText("Setup token");
  const step = page.getByRole("region", { name: "LLM provider" });

  // A field error from the engine lands on the field.
  await tabTo(page, step.getByLabel("Base URL"));
  await page.keyboard.type("not a url");
  await tabTo(page, step.getByLabel("Model"));
  await page.keyboard.type("muse-spark");
  await tabTo(page, step.getByLabel("API key", { exact: true }));
  await expect(step.getByLabel("API key", { exact: true })).toBeFocused(); // not set yet: the input is shown at once
  await page.keyboard.type("sk-example-not-real");
  await page.keyboard.press("Enter");
  await expect(step.getByLabel("Base URL")).toHaveAccessibleDescription(/base_url/);
  await step.getByLabel("Base URL").focus();
  await page.keyboard.press("Control+a");
  await page.keyboard.type("https://llm.example.com/v1");
  await page.keyboard.press("Enter");
  await expect(step.getByRole("status")).toContainText("Saved.");
  const cont = step.getByRole("button", { name: "Continue" });
  await expect(cont).toHaveAccessibleDescription(/Test the provider first/);
  await tabTo(page, step.getByRole("button", { name: "Test" }));
  await page.keyboard.press("Enter");
  await expect(step.getByRole("group", { name: "LLM test result" })).toContainText("Test passed");
  await expect(cont).not.toHaveAttribute("aria-disabled", "true");
  await tabTo(page, cont);
  await page.keyboard.press("Enter");

  const sandbox = page.getByRole("region", { name: "Sandbox" });
  await expect(page.getByRole("heading", { name: "Sandbox", level: 2 })).toBeFocused();
  await tabTo(page, sandbox.getByLabel("Host"));
  await page.keyboard.type("splunk.example.com");
  await tabTo(page, sandbox.getByLabel("Search token", { exact: true }));
  await page.keyboard.type("tok-search");
  await page.keyboard.press("Tab");
  await page.keyboard.type("tok-deploy");
  await page.keyboard.press("Enter");
  await expect(sandbox.getByRole("status")).toContainText("Saved.");
  await tabTo(page, sandbox.getByRole("button", { name: "Test" }));
  await page.keyboard.press("Enter");
  await expect(sandbox.getByRole("group", { name: "Sandbox test result" })).toContainText("TLS certificate not verified");
  await tabTo(page, sandbox.getByRole("button", { name: "Continue" }));
  await page.keyboard.press("Enter");

  const kek = page.getByRole("region", { name: "KEK backup" });
  await expect(kek.getByLabel("Command to run")).toHaveText("sudo cat secrets/pmx_kek");
  await tabTo(page, kek.getByRole("button", { name: "Continue" }));
  await page.keyboard.press("Enter");
  await expect(kek).toContainText("Tick the box once the KEK is stored somewhere safe.");
  await tabTo(page, kek.getByLabel("I have stored a copy of the KEK somewhere safe"));
  await page.keyboard.press("Space");
  await tabTo(page, kek.getByRole("button", { name: "Continue" }));
  await page.keyboard.press("Enter");

  const prod = page.getByRole("region", { name: "Production environment (optional)" });
  await expect(prod.getByRole("link", { name: "Add one now" })).toHaveAttribute("href", "/environments/new");
  await tabTo(page, prod.getByRole("button", { name: "Later" }));
  await page.keyboard.press("Enter");
  const done = page.getByRole("region", { name: "Done" });
  await expect(done.getByRole("list", { name: "Setup checklist" })).toContainText("Back up the key encryption key (KEK) · Done");
  await tabTo(page, done.getByRole("button", { name: "Finish" }));
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL("http://localhost:3100/");
  expect(posts.filter((p) => p.startsWith("PUT llm")).map((p) => JSON.parse(p.slice(8)).values.api_key)).toEqual(["sk-example-not-real", "sk-example-not-real"]);
  expect(posts.at(-1)).toBe("POST kek");
  expect(await page.content()).not.toContain("tok-search");
});

test("the wizard resumes at the first open step, and the LLM step can be skipped", async ({ page }) => {
  await mockShell(page);
  await page.route("**/api/engine/setup/status", (r) => r.fulfill({ json: setupStatus({ llm_configured: true, llm_tested: true }) }));
  await page.goto("/setup/continue");
  await expect(page.getByRole("status").filter({ hasText: "Welcome back. Continue at: Sandbox" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Sandbox", level: 2 })).toBeVisible();
  await page.getByRole("navigation", { name: "Setup steps" }).getByRole("button", { name: /LLM provider/ }).click();
  await page.route("**/api/engine/setup/status", (r) => r.fulfill({ json: setupStatus() }));
  await page.goto("/setup/continue");
  await page.getByRole("button", { name: "Skip for now" }).click();
  await expect(page.getByRole("heading", { name: "Sandbox", level: 2 })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Setup steps" })).toContainText("Skipped");
});

test("the wizard as a viewer: every action is Admin only", async ({ page }) => {
  await mockShell(page);
  await signedInAs(page, "viewer");
  await page.goto("/setup/continue?step=kek");
  await expect(page.getByRole("button", { name: "Continue" })).toHaveAccessibleDescription("Admin only");
  await page.goto("/setup/continue?step=llm");
  await expect(page.getByRole("button", { name: "Save" })).toHaveAccessibleDescription("Admin only");
  await expect(page.getByLabel("Base URL")).toHaveCount(0);
});

test("schema-driven: an unknown group shows up on General with its fields", async ({ page }) => {
  await mockShell(page);
  await page.route("**/api/engine/settings/groups", (r) => r.fulfill({ json: [...GROUPS, { group: "zeta", version: 1, fields: [{ name: "colour_count", secret: false, scopes: ["platform"], env: null, default: 3, schema: { type: "integer" } }] }] }));
  await page.route("**/api/engine/settings/zeta", (r) => r.fulfill({ json: { group: "zeta", scope: { environment: "", client: "", level: "platform" }, version: 0, fields: { colour_count: { source: "default", read_only: false, secret: false, set_here: false, settable_here: true, value: 3 } } } }));
  await page.goto("/settings/general");
  await expect(page.getByRole("heading", { name: "Zeta", level: 2 })).toBeVisible();
  await expect(page.getByLabel("Colour count")).toHaveValue("3");
});
