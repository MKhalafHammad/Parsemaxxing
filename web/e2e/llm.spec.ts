import type { Page, Route } from "@playwright/test";

import { expect, signedInAs, test } from "./fixtures";
import { agent, AGENTS, mockShell, provider, PROVIDERS, USAGE, VIEWS } from "./shell-fixtures";

// Phase 16 screens: LLM providers and agents, Budgets, Data policies (engine mocked, example.com only).
const KEY = "sk-example-not-real-4242";

/** Record requests to an exact engine path and method; answer with `reply`. */
function record(page: Page, path: string, method: string, reply: (body: Record<string, unknown>) => object) {
  const bodies: Record<string, unknown>[] = [];
  void page.route((url) => url.pathname === `/api/engine${path}`, (r: Route) => {
    if (r.request().method() !== method) return r.fallback();
    const body = JSON.parse(r.request().postData() || "{}");
    bodies.push(body);
    return r.fulfill(reply(body) as never);
  });
  return bodies;
}

test("providers table: hosting, last test, price and users; untested providers can't be assigned", async ({ page }) => {
  await mockShell(page);
  const puts = record(page, "/llm/agents/extraction", "PUT", () => ({ json: agent("extraction", { primary: "local", version: 2 }) }));
  await page.goto("/settings/llm");
  await expect(page.getByRole("heading", { name: "LLM providers and agents", level: 1 })).toBeVisible();
  const table = page.getByRole("table", { name: "Providers" });
  await expect(table.getByRole("row", { name: /Acme local/ })).toContainText("On-prem");
  await expect(table.getByRole("row", { name: /Acme hosted/ })).toContainText("Hosted");
  await expect(table.getByRole("row", { name: /Acme hosted/ })).toContainText("Passed");
  await expect(table.getByRole("row", { name: /Acme hosted/ })).toContainText("2 at once$3.00 in · $15.00 out");
  await expect(table.getByRole("row", { name: /Acme hosted/ })).toContainText("Profiler, Index-time, Extraction, CIM mapper");
  await expect(table.getByRole("row", { name: /Acme fresh/ })).toContainText("Not tested");
  await expect(table.getByRole("row", { name: /Acme broken/ })).toContainText("Failed");
  await expect(table.getByRole("row", { name: /Acme local/ })).toContainText("Warning: Plain http://: requests and samples cross the network unencrypted.");
  await expect(table.getByRole("row", { name: /Acme hosted/ })).not.toContainText("Warning");
  await expect(page.getByRole("table", { name: "Agents" }).getByRole("row", { name: /Extraction/ })).toContainText("Ready");
  // The v1 form is only for the read-only default row.
  await expect(page.getByRole("form", { name: "Default provider settings" })).toHaveCount(0);

  const agents = page.getByRole("table", { name: "Agents" });
  await expect(agents.getByRole("row", { name: /Router/ })).toContainText("Planned (Phase 23)");
  await expect(agents.getByRole("row", { name: /Drift Analyst/ })).toContainText("Planned (Phase 22)");
  await expect(page.getByText("used only on infrastructure errors, never to retry bad output")).toBeVisible();
  const primary = page.getByLabel("Primary model for Extraction");
  await expect(primary.locator("option", { hasText: "Acme fresh" })).toBeDisabled();
  await expect(primary.locator("option", { hasText: "Acme fresh" })).toContainText("not tested");
  await expect(primary.locator("option", { hasText: "Acme broken" })).toBeDisabled();
  await expect(primary.locator("option", { hasText: "Acme local" })).toBeEnabled();
  // The fallback never offers the primary.
  await expect(page.getByLabel("Fallback model for Extraction").locator("option", { hasText: "Acme hosted" })).toHaveCount(0);
  const save = page.getByRole("button", { name: "Save models for Extraction" });
  await expect(save).toBeDisabled();
  await primary.selectOption("local");
  await page.getByLabel("Fallback model for Extraction").selectOption("hosted");
  await save.click();
  await expect(page.getByRole("status").filter({ hasText: "Saved the models for Extraction." })).toBeVisible();
  expect(puts).toEqual([{ primary: "local", fallback: "hosted", expected_version: 1 }]);
});

test("an agent on a hosted provider while a customer forbids hosted models shows that customer", async ({ page }) => {
  await mockShell(page, { agents: [agent("extraction", { blocked_by: [{ environment: "", client: "Initech", provider: "hosted" }] }), ...AGENTS.filter((a) => a.agent !== "extraction")] });
  await page.goto("/settings/llm");
  const row = page.getByRole("table", { name: "Agents" }).getByRole("row", { name: /Extraction/ });
  await expect(row).toContainText("Warning: Runs for Initech can't start: Initech's data policy allows only on-prem models, and Acme hosted is hosted.");
  await expect(row.getByRole("link", { name: "Open Data policies" })).toHaveAttribute("href", "/settings/data-policies");
});

test("add provider: a preset fills the URL, Azure fields only for Azure, the key is write-only", async ({ page }) => {
  await mockShell(page);
  const posts = record(page, "/llm/providers", "POST", (b) => ({ status: 201, json: provider(String(b.id), { ...b, api_key: undefined, probe: null }) }));
  await page.goto("/settings/llm");
  await page.getByRole("button", { name: "Add provider" }).click();
  const dlg = page.getByRole("dialog", { name: "Add provider" });
  await dlg.getByLabel("Preset").selectOption("Ollama");
  await expect(dlg.getByLabel("Base URL")).toHaveValue("http://localhost:11434/v1");
  await expect(dlg.getByLabel("On-prem: samples stay on your network")).toBeChecked();
  await expect(dlg.getByText("Hosted: samples leave your network, unmasked until masking lands (Phase 21)")).toBeVisible();
  await expect(dlg.getByLabel("Azure deployment name")).toHaveCount(0);
  await dlg.getByLabel("Preset").selectOption("Azure OpenAI");
  await expect(dlg.getByLabel("Azure deployment name")).toBeVisible();
  await expect(dlg.getByLabel(/^Hosted: samples leave your network/)).toBeChecked();
  // The Azure template URL is not a valid URL until the resource is filled in.
  await dlg.getByLabel("Name", { exact: true }).fill("Acme Azure");
  await dlg.getByLabel("ID", { exact: true }).fill("Bad ID");
  await dlg.getByRole("button", { name: "Add provider" }).click();
  await expect(dlg.getByLabel("ID", { exact: true })).toHaveAccessibleDescription(/lowercase letters/);
  await expect(dlg.getByLabel("Base URL")).toHaveAccessibleDescription(/Replace <resource> with your Azure resource name/);
  await expect(dlg.getByLabel("Azure API version")).toHaveAccessibleDescription(/2024-10-21/);
  expect(posts).toEqual([]);
  await dlg.getByLabel("ID", { exact: true }).fill("acme-azure");
  await dlg.getByLabel("Base URL").fill("https://acme.openai.azure.example.com");
  await dlg.getByLabel("Model").fill("acme-model-1");
  await dlg.getByLabel("Azure deployment name").fill("acme-deploy");
  await dlg.getByLabel("Azure API version").fill("2024-10-21");
  await dlg.getByLabel("API key", { exact: true }).fill(KEY);
  await dlg.getByText(/^Advanced/).click();
  await dlg.getByLabel("Calls at once").fill("4");
  await dlg.getByRole("button", { name: "Add provider" }).click();
  await expect(dlg).toBeHidden();
  await expect(page.getByRole("status").filter({ hasText: "Added Acme Azure. Test it before you assign it to an agent." })).toBeVisible();
  expect(posts[0]).toMatchObject({ id: "acme-azure", kind: "azure_openai", preset: "Azure OpenAI", azure_deployment: "acme-deploy", azure_api_version: "2024-10-21", hosting: "hosted", concurrency: 4, api_key: KEY });
  expect(await page.content()).not.toContain(KEY);
});

test("edit provider: key set is shown, never prefilled; a new base URL needs the key again", async ({ page }) => {
  await mockShell(page);
  const puts = record(page, "/llm/providers/hosted", "PUT", (b) => ({ json: provider("hosted", { ...b, api_key: undefined, expected_version: undefined, probe: null, version: 2 }) }));
  await page.goto("/settings/llm");
  await page.getByRole("button", { name: "Edit… Acme hosted" }).click();
  const dlg = page.getByRole("dialog", { name: "Edit Acme hosted" });
  await expect(dlg).toContainText("Used by Profiler, Index-time, Extraction, CIM mapper. Changing the base URL, kind or model clears its test.");
  const key = dlg.getByRole("group", { name: "API key setting" });
  await expect(key).toContainText("Set, updated");
  await expect(dlg.getByLabel("New API key")).toHaveCount(0);
  await dlg.getByLabel("Base URL").fill("https://llm2.example.com/v1");
  await expect(key).toContainText("(required again)");
  await dlg.getByRole("button", { name: "Save provider" }).click();
  await expect(dlg.getByLabel("New API key")).toHaveAccessibleDescription(/Enter the API key again/);
  expect(puts).toEqual([]);
  await dlg.getByLabel("New API key").fill(KEY);
  await dlg.getByRole("button", { name: "Save provider" }).click();
  await expect(page.getByRole("status").filter({ hasText: "test it again" })).toBeVisible();
  expect(puts[0]).toMatchObject({ id: "hosted", base_url: "https://llm2.example.com/v1", api_key: KEY, expected_version: 1 });
  expect(await page.content()).not.toContain(KEY);

  // Unchanged URL: the key is kept (not sent).
  await page.getByRole("button", { name: "Edit… Acme hosted" }).click();
  await page.getByRole("dialog").getByLabel("Name", { exact: true }).fill("Acme hosted two");
  await page.getByRole("dialog").getByRole("button", { name: "Save provider" }).click();
  await expect(page.getByRole("dialog")).toBeHidden();
  expect(puts[1]).not.toHaveProperty("api_key");
});

test("Test shows each mode tried; remove is confirmed and blocked while in use", async ({ page }) => {
  await mockShell(page);
  const failed = { ok: false, mode: null, latency_ms: 900, tries: [{ mode: "json_schema", ok: false, error: "BadRequestError 400" }, { mode: "tool_call", ok: false, error: "BadRequestError 400" }, { mode: "json_mode", ok: true, error: null }], usage: { input_tokens: 30, output_tokens: 9, cost_usd: 0.0002 } };
  const tests = record(page, "/llm/providers/fresh/test", "POST", () => ({ json: { ...failed, ok: true, mode: "json_mode" } }));
  const deletes = record(page, "/llm/providers/fresh", "DELETE", () => ({ status: 204, body: "" }));
  await page.goto("/settings/llm");
  await page.getByRole("button", { name: "Test Acme fresh" }).click();
  const result = page.getByRole("group", { name: "Test result: Acme fresh" });
  await expect(result.getByRole("list", { name: "Modes tried" }).getByRole("listitem")).toHaveCount(3);
  await expect(result).toContainText("JSON schema (strict)");
  await expect(result).toContainText("BadRequestError 400");
  await expect(result).toContainText("JSON mode plus validation");
  await expect(result).toContainText("Worked");
  await expect(result).toContainText("Uses JSON mode plus validation · 900 ms");
  expect(tests).toHaveLength(1);

  await expect(page.getByRole("button", { name: "Remove… Acme hosted" })).toHaveCount(0);
  await expect(page.getByRole("table", { name: "Providers" }).getByRole("row", { name: /Acme hosted/ })).toContainText("In use");
  await page.getByRole("button", { name: "Remove… Acme fresh" }).click();
  const dlg = page.getByRole("alertdialog", { name: "Remove provider Acme fresh?" });
  await expect(dlg.getByRole("button", { name: "Cancel" })).toBeFocused();
  await dlg.getByRole("button", { name: "Remove provider" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Removed Acme fresh and its stored API key." })).toBeVisible();
  expect(deletes).toHaveLength(1);
});

test("kill switch: destructive confirmation, then the state banner", async ({ page }) => {
  await mockShell(page);
  const kills = record(page, "/admin/kill", "POST", (b) => ({ json: { kill_switch: b.on } }));
  await page.goto("/settings/llm");
  await expect(page.getByRole("heading", { name: "Model calls are on" })).toBeVisible();
  await page.getByRole("button", { name: "Stop all model calls…" }).click();
  const dlg = page.getByRole("alertdialog", { name: "Stop all model calls?" });
  await expect(dlg).toContainText("Every running run pauses at its next model call. No data is lost.");
  await expect(dlg.getByRole("button", { name: "Cancel" })).toBeFocused();
  await dlg.getByRole("button", { name: "Cancel" }).click();
  expect(kills).toEqual([]);
  await page.getByRole("button", { name: "Stop all model calls…" }).click();
  await dlg.getByRole("button", { name: "Stop model calls" }).click();
  await expect(page.getByRole("heading", { name: "Model calls are stopped" })).toBeVisible();
  expect(kills).toEqual([{ on: true }]);
  await page.getByRole("button", { name: "Resume model calls…" }).click();
  await page.getByRole("alertdialog", { name: "Resume model calls?" }).getByRole("button", { name: "Resume model calls" }).click();
  await expect(page.getByRole("heading", { name: "Model calls are on" })).toBeVisible();
  expect(kills).toEqual([{ on: true }, { on: false }]);
});

test("v1 default row: read-only in the table, edited on the default provider form", async ({ page }) => {
  await mockShell(page, { providers: [provider("default", { source: "v1", probe: null, used_by: ["profiler"], version: 0 })], agents: [agent("profiler", { primary: "default" })] });
  await page.goto("/settings/llm");
  const row = page.getByRole("table", { name: "Providers" }).getByRole("row", { name: /Default/ });
  await expect(row).toContainText("Default (v1 settings)");
  await expect(row.getByRole("button")).toHaveCount(0);
  await expect(page.getByRole("form", { name: "Default provider settings" })).toBeVisible();
  // The saved v1 default stays shown as the agent's primary.
  await expect(page.getByLabel("Primary model for Profiler")).toHaveValue("default");
});

test("Budgets: use today as meters with text, caps saved per group", async ({ page }) => {
  await mockShell(page);
  const puts = record(page, "/settings/run", "PUT", () => ({ json: { ...VIEWS.run, version: 2 } }));
  await page.goto("/settings/budgets");
  await expect(page.getByRole("heading", { name: "Budgets", level: 1 })).toBeVisible();
  const tokens = page.getByRole("meter", { name: "Tokens today" });
  await expect(tokens).toHaveAttribute("aria-valuetext", "1,700,000 of 2,000,000 tokens (85%) · Near the cap");
  await expect(page.getByRole("meter", { name: "Cost today" })).toHaveAttribute("aria-valuetext", "$12.50 of $50.00 (25%)");
  await expect(page.getByText("3 budget hits in the last 7 days.")).toBeVisible();
  await expect(page.getByRole("form", { name: "Per-run token cap settings" }).getByLabel("Token cap per run")).toHaveValue("200000");
  const caps = page.getByRole("form", { name: "Cost and daily caps settings" });
  await caps.getByLabel("Cost cap per run (USD)").fill("2.5");
  await caps.getByRole("button", { name: "Save" }).click();
  await expect(caps.getByRole("status")).toContainText("Saved.");
  expect(puts[0]).toEqual({ values: { run_cost_cap_usd: 2.5 }, unset: [], expected_version: 1 });
  await expect(page.getByRole("table", { name: "Calls at once per provider" }).getByRole("row")).toHaveCount(PROVIDERS.length + 1);
});

test("Data policies: hosted models allowed is a platform setting; per customer is planned", async ({ page }) => {
  await mockShell(page);
  const puts = record(page, "/settings/data_policy", "PUT", () => ({ json: { ...VIEWS.data_policy, version: 2 } }));
  await page.goto("/settings/data-policies");
  await expect(page.getByRole("main").getByText(/Policies per customer on a shared environment: Planned/)).toBeVisible();
  await expect(page.getByRole("main")).toContainText("exactly as uploaded");
  await expect(page.getByRole("main")).toContainText("each production environment overrides them on its Data policy tab");
  const form = page.getByRole("form", { name: "Model egress settings" });
  await expect(form.getByLabel("Hosted models allowed")).not.toBeChecked(); // fail safe default
  await form.getByLabel("Hosted models allowed").check();
  await form.getByRole("button", { name: "Save" }).click();
  const dlg = page.getByRole("alertdialog", { name: "Allow hosted models?" });
  await expect(dlg).toContainText("unmasked until masking lands (Phase 21)");
  await expect(dlg.getByRole("button", { name: "Cancel" })).toBeFocused();
  await dlg.getByRole("button", { name: "Cancel" }).click();
  expect(puts).toEqual([]);
  await form.getByRole("button", { name: "Save" }).click();
  await dlg.getByRole("button", { name: "Allow hosted models" }).click();
  await expect(form.getByRole("status")).toContainText("Saved.");
  expect(puts[0]).toEqual({ values: { hosted_models_allowed: true }, unset: [], expected_version: 1 });
});

test("settings navigation follows the spec order", async ({ page }) => {
  await mockShell(page);
  await page.goto("/settings/llm");
  const links = page.getByRole("navigation", { name: "Settings" }).getByRole("link");
  await expect(links).toHaveText(["General", "LLM providers and agents", "Budgets", "Sandbox Splunk", "Authentication and LDAP", "Users", "API tokens", "Data policies", "Security health", "Audit log", "Settings history", "About"]);
});

test("viewer: every Phase 16 admin control is disabled with Admin only, and sends nothing", async ({ page }) => {
  await mockShell(page);
  await signedInAs(page, "viewer");
  let writes = 0;
  await page.route(/\/api\/engine\/(llm|admin|settings)\//, (r) => (r.request().method() === "GET" ? r.fallback() : (writes++, r.fulfill({ status: 403, json: {} }))));
  await page.goto("/settings/llm");
  for (const name of ["Add provider", "Stop all model calls…", "Test Acme hosted", "Edit… Acme hosted", "Remove… Acme fresh", "Save models for Extraction"]) {
    const b = page.getByRole("button", { name, exact: true });
    await expect(b, name).toHaveAccessibleDescription("Admin only");
    await b.click({ force: true });
  }
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  await expect(page.getByLabel("Primary model for Extraction")).toBeDisabled();
  for (const path of ["/settings/budgets", "/settings/data-policies"]) {
    await page.goto(path);
    await expect(page.getByRole("button", { name: "Save" }).first()).toHaveAccessibleDescription("Admin only");
  }
  expect(writes).toBe(0);
});

test("Budgets: a meter at its cap says Cap reached", async ({ page }) => {
  await mockShell(page, { usage: { ...USAGE, tokens_today: 2_000_000 } });
  await page.goto("/settings/budgets");
  await expect(page.getByRole("meter", { name: "Tokens today" })).toHaveAttribute("aria-valuetext", /Cap reached: runs wait until 00:00 UTC$/);
  await expect(page.getByText(/Cap reached/)).toBeVisible();
});

test("agent rows warn when no model is assigned or the assigned provider isn't passing", async ({ page }) => {
  await mockShell(page, { agents: [agent("profiler", { primary: null }), agent("extraction", { primary: "fresh", fallback: "broken" }), ...AGENTS.filter((a) => !["profiler", "extraction"].includes(a.agent))] });
  await page.goto("/settings/llm");
  const agents = page.getByRole("table", { name: "Agents" });
  await expect(agents.getByRole("row", { name: /Profiler/ })).toContainText("Warning: Runs can't start: no model assigned.");
  const row = agents.getByRole("row", { name: /Extraction/ });
  await expect(row).toContainText("Acme fresh isn't tested");
  await expect(row).toContainText("Acme broken failed its last test");
  // The saved provider stays selectable, but is always labelled.
  await expect(page.getByLabel("Primary model for Extraction").locator("option:checked")).toHaveText("Acme fresh (hosted): not tested");
});

test("providers: hosted over http and hosted with no prices are warned", async ({ page }) => {
  await mockShell(page, { providers: [provider("plain", { name: "Acme plain", base_url: "http://llm.example.com/v1", price_in_per_mtok: 0, price_out_per_mtok: 0 })] });
  await page.goto("/settings/llm");
  const row = page.getByRole("table", { name: "Providers" }).getByRole("row", { name: /Acme plain/ });
  await expect(row).toContainText("Plain http:// for a hosted provider: the engine refuses it. Use https://.");
  await expect(row).toContainText("Prices are 0, so cost caps can't apply to this provider.");
});

test("kill switch: a failed state read keeps the stop control; the shell banner shows on every page", async ({ page }) => {
  await mockShell(page);
  await page.route("**/api/engine/llm/usage", (r) => r.fulfill({ status: 503, json: { error: { code: "e", message: "down", request_id: "r" } } }));
  await page.goto("/settings/llm");
  await expect(page.getByRole("heading", { name: "Couldn't read the kill switch state." })).toBeVisible();
  await expect(page.getByRole("button", { name: "Stop all model calls…" })).toBeVisible();

  await signedInAs(page, "viewer");
  await page.route("**/api/engine/llm/usage", (r) => r.fulfill({ json: { ...USAGE, kill_switch: true } }));
  for (const path of ["/runs", "/", "/settings/general"]) {
    await page.goto(path);
    const banner = page.getByRole("banner").getByRole("status").filter({ hasText: "Model calls are stopped. Runs wait at their next model call; no data is lost." });
    await expect(banner, path).toBeVisible();
    await expect(banner.getByRole("link", { name: "Open LLM providers and agents" })).toHaveAttribute("href", "/settings/llm");
  }
});

test("at 1280 px the provider actions and the agent selects fit", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1000 });
  await mockShell(page);
  await page.goto("/settings/llm");
  const remove = page.getByRole("button", { name: "Remove… Acme local" });
  await remove.scrollIntoViewIfNeeded();
  await expect(remove).toBeInViewport();
  const section = page.getByRole("region", { name: "Providers" });
  const [b, s] = [await remove.boundingBox(), await section.boundingBox()];
  expect(b!.x + b!.width).toBeLessThanOrEqual(s!.x + s!.width);
  expect((await page.getByLabel("Primary model for Extraction").boundingBox())!.width).toBeGreaterThanOrEqual(200);
});

test("the v1 default row's problem shows on the row and above the default form", async ({ page }) => {
  const problem = "The default provider uses http://. Register it as an on-prem provider in Settings → LLM providers and agents, or use https";
  await mockShell(page, { providers: [provider("default", { source: "v1", probe: null, version: 0, base_url: "http://llm.example.com/v1", problem })] });
  await page.goto("/settings/llm");
  await expect(page.getByRole("table", { name: "Providers" }).getByRole("row", { name: /Default/ })).toContainText(`Warning: ${problem}`);
  await expect(page.getByText(`Warning: ${problem}`)).toHaveCount(2);
  await expect(page.getByRole("form", { name: "Default provider settings" })).toBeVisible();
});

test("the setup checklist's data policy item links to Data policies", async ({ page }) => {
  await mockShell(page, { setup: { complete: false, items: [{ id: "data_policy", done: false, blocked: false, optional: false, planned: false, reason: "Hosted models are off." }] } });
  await page.goto("/");
  const item = page.getByRole("list", { name: "Setup checklist" }).getByRole("listitem").filter({ hasText: "Allow hosted models, or assign on-prem models" });
  await expect(item.getByRole("link", { name: /Open Data policies/ })).toHaveAttribute("href", "/settings/data-policies");
});
