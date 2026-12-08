import type { Page, Route } from "@playwright/test";

import { expect, signedInAs, test } from "./fixtures";
import { ENVIRONMENTS, env, GLOBEX_NODES, mockShell, node, tabTo } from "./shell-fixtures";

// Phase 17 environment screens (engine mocked; example.com hosts only).

/** Record requests to an exact engine path and method; answer with `reply`. */
function record(page: Page, path: string, method: string, reply: (body: Record<string, unknown>) => object = () => ({ json: {} })) {
  const bodies: Record<string, unknown>[] = [];
  void page.route((url) => url.pathname === `/api/engine${path}`, (r: Route) => {
    if (r.request().method() !== method) return r.fallback();
    const body = JSON.parse(r.request().postData() || "{}");
    bodies.push(body);
    return r.fulfill(reply(body) as never);
  });
  return bodies;
}

for (const role of ["admin", "viewer"] as const) {
  test(`environments list: grouped cards with health, versions and attention lines (${role})`, async ({ page }) => {
    await mockShell(page);
    await signedInAs(page, role);
    const tests = record(page, "/environments/globex-prod/test", "POST");
    await page.goto("/environments");
    await expect(page.getByRole("heading", { name: "Environments", level: 1 })).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Environments" })).toHaveAttribute("aria-current", "page");
    // Customer groups first, then Shared (MSSP), sandboxes last.
    await expect(page.locator("main h2")).toHaveText(["Globex", "Initech", "Shared (MSSP)", "Sandboxes"]);

    const card = page.getByRole("listitem", { name: "globex-prod" });
    await expect(card).toContainText("Failing");
    await expect(card).toContainText("Globex");
    await expect(card).toContainText("Production");
    await expect(card).toContainText("Dedicated");
    await expect(card).toContainText("Splunk 10.4.0 · CIM 6.3.0 · Managed delivery");
    await expect(card).toContainText("Sandbox: lab");
    const attention = card.getByRole("list", { name: "Needs attention: globex-prod" });
    await expect(attention).toContainText("The deploy_token of sh1.globex.example.com expires in 2 days.");
    await expect(attention).toContainText("The search_token of sh1.globex.example.com expires in 6 days.");
    await expect(attention).not.toContainText("on the sandbox lab");
    await expect(attention.getByRole("link", { name: "+1 more for globex-prod" })).toHaveAttribute("href", "/environments/globex-prod/overview");
    await expect(page.getByRole("listitem", { name: "msp-shared-1" })).toContainText("Shared (MSSP)");
    await expect(page.getByRole("listitem", { name: "initech-offline" })).toContainText("No connection (handoff only)");
    // Handoff-only: nothing to test.
    await expect(page.getByRole("listitem", { name: "initech-offline" }).getByRole("button", { name: /Test connection/ })).toHaveCount(0);

    // Filters, then Clear filters.
    await page.getByLabel("Health").selectOption("failing");
    await expect(page.locator("main h3")).toHaveText(["globex-prod"]);
    await page.getByRole("button", { name: "Clear filters" }).click();
    await expect(page.locator("main h3")).toHaveCount(4);

    const add = page.getByRole("link", { name: "Add environment" });
    const test_ = card.getByRole("button", { name: "Test connection globex-prod" });
    if (role === "admin") {
      await test_.click();
      await expect.poll(() => tests.length).toBe(1);
      await expect(add).toHaveAttribute("href", "/environments/new");
    } else {
      await expect(add).toHaveAttribute("aria-disabled", "true");
      await expect(test_).toHaveAttribute("aria-disabled", "true");
      await expect(page.getByText("Admin only").first()).toBeVisible();
      await test_.click({ force: true });
      expect(tests).toEqual([]);
    }
  });
}

test("only the sandbox: the empty state names the next action", async ({ page }) => {
  await mockShell(page);
  await page.route("**/api/engine/environments", (r) => r.fulfill({ json: { environments: [ENVIRONMENTS[0]] } }));
  await page.goto("/environments");
  await expect(page.getByRole("main")).toContainText("No production environment yet. Your sandbox is ready; add the Splunk your add-ons should run on.");
  await signedInAs(page, "viewer");
  await page.reload();
  await expect(page.getByRole("main")).toContainText("Only the sandbox is set up.");
});

test("the context switcher lists environments from the engine, customer first, and the list highlights the choice", async ({ page }) => {
  await mockShell(page);
  await page.goto("/environments");
  const envSelect = page.getByLabel("Environment", { exact: true });
  await expect(envSelect.locator("option")).toHaveText(["All environments", "globex-prod (Production, Failing)", "initech-offline (Production, No connection (handoff only))", "msp-shared-1 (Production, Warning)", "lab (Sandbox, Healthy)"]);
  await page.getByLabel("Customer", { exact: true }).first().selectOption("initech");
  await expect(page).toHaveURL(/\?customer=initech$/);
  await expect(envSelect.locator("option")).toHaveText(["All Initech environments", "initech-offline (Production, No connection (handoff only))", "msp-shared-1 (Production, Warning)", "lab (Sandbox, Healthy)"]);
  // Sandboxes follow the customer's production environments.
  await expect(page.locator("main h3")).toHaveText(["initech-offline", "msp-shared-1", "lab"]);
  await envSelect.selectOption("msp-shared-1");
  await expect(page).toHaveURL(/\?customer=initech&env=msp-shared-1$/);
  await expect(page.getByRole("listitem", { name: "msp-shared-1" })).toContainText("Selected in the context switcher");
  await page.getByRole("button", { name: "Show the whole platform" }).click();
  await expect(page).toHaveURL(/\/environments$/);
});

for (const role of ["admin", "viewer"] as const) {
  test(`customers tab: environments, retention, add customer (${role})`, async ({ page }) => {
    await mockShell(page);
    await signedInAs(page, role);
    const posts = record(page, "/customers", "POST", (b) => ({ json: { ...b, version: 1, created_at: "2026-12-01T09:00:00+00:00", updated_at: "2026-12-01T09:00:00+00:00" } }));
    await page.goto("/environments/customers");
    await expect(page.getByRole("link", { name: "Customers" })).toHaveAttribute("aria-current", "page");
    const table = page.getByRole("table", { name: "Customers" });
    const globex = table.getByRole("row", { name: /Globex/ });
    await expect(globex).toContainText("globex-prod");
    await expect(globex).toContainText("msp-shared-1");
    await expect(globex).toContainText("indexes cus_globex_*");
    await expect(table.getByRole("row", { name: /Initech/ })).toContainText("7 days");
    await expect(page.getByRole("navigation", { name: "Environments section" }).getByRole("link")).toHaveText(["Environments", "Customers", "CIM library", "Spec bundles"]);
    const add = page.getByRole("button", { name: "Add customer" });
    if (role === "viewer") {
      await expect(add).toHaveAttribute("aria-disabled", "true");
      await expect(table.getByRole("button", { name: /Edit…|Remove…/ })).toHaveCount(0);
      return;
    }
    await add.click();
    const dialog = page.getByRole("dialog", { name: "Add customer" });
    await dialog.getByLabel("Display name").fill("Acme");
    await dialog.getByLabel("Slug").fill("Acme Corp");
    await dialog.getByRole("button", { name: "Add customer" }).click();
    await expect(dialog).toContainText("Use 2 to 32 lowercase letters, digits or hyphens");
    await dialog.getByLabel("Slug").fill("-acme"); // engine CustomerId: starts with a letter or digit
    await dialog.getByRole("button", { name: "Add customer" }).click();
    await expect(dialog).toContainText("starting with a letter or digit");
    await dialog.getByLabel("Slug").fill("acme");
    await dialog.getByLabel("Real-data retention (days)").fill("31");
    await dialog.getByRole("button", { name: "Add customer" }).click();
    await expect(dialog).toContainText("No setting allows more than 30 days.");
    await dialog.getByLabel("Real-data retention (days)").fill("14");
    await dialog.getByRole("button", { name: "Add customer" }).click();
    await expect(dialog).toBeHidden();
    expect(posts).toEqual([{ id: "acme", name: "Acme", sample_retention_days: 14 }]);
  });
}

test("environment page: sticky identity header, tabs as links in design order, problem marked on its tab", async ({ page }) => {
  await mockShell(page);
  await page.goto("/environments/globex-prod");
  // The switcher follows the page: this environment and its customer.
  await expect(page).toHaveURL(/\/environments\/globex-prod\/overview\?(?=.*\benv=globex-prod\b)(?=.*\bcustomer=globex\b)/);
  await expect(page.getByLabel("Environment", { exact: true })).toHaveValue("globex-prod");
  await expect(page.getByRole("heading", { name: "globex-prod", level: 1 })).toBeVisible();
  const tabs = page.getByRole("tablist", { name: "globex-prod tabs" }).getByRole("tab");
  await expect(tabs).toHaveText(["Overview, 3 problems", "Connection, 1 failing", "Credentials", "Deployment", "CIM and versions", "Sandbox", "Data policy", "Discovery and drift", "History", "Danger zone"]);
  await expect(tabs.first()).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tabpanel")).toContainText("Splunk 10.4.0 here, 10.2.1 on the sandbox lab");
  await expect(page.getByRole("table", { name: "Last test per node" })).toContainText("sh2.globex.example.com");
  await page.getByRole("tab", { name: /^Credentials/ }).click();
  await expect(page).toHaveURL(/\/environments\/globex-prod\/credentials\?(?=.*\benv=globex-prod\b)(?=.*\bcustomer=globex\b)/);
  await page.goBack();
  await expect(page).toHaveURL(/\/overview\?/);
  await page.getByRole("tab", { name: /CIM and versions/ }).click();
  await expect(page.getByRole("tabpanel").getByRole("heading", { name: "CIM", level: 2 })).toBeVisible();
  await expect(page.getByRole("tabpanel")).not.toContainText("Planned (Phase 17c)");

  // A sandbox has no Sandbox, Data policy or Deployment tab and lists its linked production environments.
  await page.goto("/environments/lab/overview");
  await expect(page.getByRole("tablist").getByRole("tab")).toHaveText(["Overview", "Connection", "Credentials", "CIM and versions", "History", "Danger zone"]);
  await expect(page.getByRole("region", { name: "Linked production environments" })).toContainText("globex-prod");
  // A shared environment has Clients and indexes.
  await page.goto("/environments/msp-shared-1/overview");
  await expect(page.getByRole("tab", { name: /Clients and indexes/ })).toHaveAttribute("href", /^\/environments\/msp-shared-1\/clients(\?|$)/);
  // An unknown environment says so.
  await page.goto("/environments/nope/overview");
  await expect(page.getByRole("heading", { name: "Environment not found" })).toBeVisible();
});

for (const role of ["admin", "viewer"] as const) {
  test(`connection tab: nodes, roles, how each HF receives a package, test steps (${role})`, async ({ page }) => {
    await mockShell(page);
    await signedInAs(page, role);
    const tests = record(page, `/environments/globex-prod/nodes/${GLOBEX_NODES[1]!.id}/test`, "POST");
    const adds = record(page, "/environments/globex-prod/nodes", "POST");
    await page.goto("/environments/globex-prod/connection");
    const table = page.getByRole("table", { name: "Nodes of globex-prod" });
    await expect(table.getByRole("row", { name: /ds-hf1/ })).toContainText("DS for HFs");
    await expect(table.getByRole("row", { name: /sh2/ })).toContainText("Failed");
    await expect(table.getByRole("row", { name: /idx1/ })).toContainText("Not tested");
    const how = page.getByRole("region", { name: "How each node receives a package" });
    await expect(how).toContainText("hf1.globex.example.com: client of ds-hf1.globex.example.com (DS for HFs): through ds-hf1.globex.example.com");
    await expect(how).toContainText("idx1.globex.example.com: Recorded for discovery and read-only checks. Never receives packages.");

    await table.getByRole("button", { name: "Details for sh2.globex.example.com" }).click();
    const drawer = page.getByRole("dialog", { name: "Connection test: sh2.globex.example.com" });
    await expect(drawer).toContainText("TLS certificate: Failed");
    await expect(drawer).toContainText("Fix: Upload the CA that signed this certificate, or check the host name.");
    await drawer.getByRole("button", { name: "Close" }).click();

    const test_ = table.getByRole("button", { name: "Test sh2.globex.example.com" });
    if (role === "viewer") {
      await expect(test_).toHaveAttribute("aria-disabled", "true");
      await expect(table.getByRole("button", { name: /^Edit|Remove node/ })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Add node" })).toHaveAttribute("aria-disabled", "true");
      return;
    }
    await test_.click();
    await expect.poll(() => tests.length).toBe(1);
    await table.getByRole("button", { name: "Remove node… sh2.globex.example.com" }).click();
    const removal = page.getByRole("alertdialog", { name: "Remove sh2.globex.example.com from globex-prod?" });
    await expect(removal.getByRole("group", { name: "Context" })).toContainText("globex-prod");
    await removal.getByRole("button", { name: "Cancel" }).click();

    await page.getByRole("button", { name: "Add node" }).click();
    const dialog = page.getByRole("dialog", { name: "Add node to globex-prod" });
    await dialog.getByLabel("Host").fill("hf2.globex.example.com");
    await dialog.getByRole("button", { name: "Add node" }).click();
    await expect(dialog).toContainText("Enter the management URL with https://");
    await expect(dialog).toContainText("Tick at least one role.");
    await dialog.getByLabel("Management URL").fill("https://hf2.globex.example.com:8089");
    await dialog.getByLabel("Heavy forwarder").check();
    await dialog.getByLabel("Client of a deployment server for heavy forwarders").selectOption({ label: "ds-hf1.globex.example.com" });
    await dialog.getByRole("button", { name: "Add node" }).click();
    await expect(dialog).toBeHidden();
    expect(adds).toEqual([
      { host: "hf2.globex.example.com", management_url: "https://hf2.globex.example.com:8089", roles: ["heavy_forwarder"], serves: [], customer_id: null, ds_node_id: GLOBEX_NODES[2]!.id, verify_tls: true },
    ]);
  });
}

test("connection tab on a handoff-only environment: no tests, topology entered by hand", async ({ page }) => {
  await mockShell(page);
  await page.goto("/environments/initech-offline/connection");
  await expect(page.getByRole("tabpanel")).toContainText("No connection: Parsemaxxing has no network path to this environment. Topology and versions are entered by hand.");
  await expect(page.getByRole("button", { name: /^Test|Run all tests|Re-discover/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Add node" })).toBeVisible();
});

test("re-discover proposes nodes; nothing is added without a tick and known hosts are marked", async ({ page }) => {
  await mockShell(page);
  const discover = record(page, "/environments/globex-prod/discover", "POST", () => ({
    json: {
      proposals: [
        { host: "sh1.globex.example.com", management_url: "https://sh1.globex.example.com:8089", roles: ["search_head"], source: "this node" },
        { host: "sh3.globex.example.com", management_url: "https://sh3.globex.example.com:8089", roles: ["search_head", "shc_member"], source: "SHC member list" },
        { host: "hf9.globex.example.com", management_url: "https://hf9.globex.example.com:8089", roles: ["heavy_forwarder"], source: "deployment server clients" },
      ],
    },
  }));
  const confirm = record(page, "/environments/globex-prod/discover/confirm", "POST");
  await page.goto("/environments/globex-prod/connection");
  await page.getByRole("button", { name: "Re-discover" }).click();
  const dialog = page.getByRole("dialog", { name: "Re-discover globex-prod" });
  await dialog.getByLabel("Search head URL").fill("https://sh1.globex.example.com:8089");
  await dialog.getByLabel("Read token (parsemaxxing_read)").fill("example-read-token-not-real");
  await dialog.getByLabel("Verify TLS certificates").uncheck();
  await dialog.getByRole("button", { name: "Discover nodes" }).click();
  await expect(dialog).toContainText("Already in this environment");
  // appsec P17-H1: the token and the TLS choice are the entry node's only; DS-reported nodes are unverified.
  await expect(dialog).toContainText("Only the entry node (sh1.globex.example.com) gets this read token and has TLS verification off.");
  await expect(dialog).toContainText('show "Not set" on the Credentials tab');
  await expect(dialog.locator("label", { hasText: "hf9.globex.example.com" })).toContainText("Reported by the node, not verified");
  await expect(dialog.locator("label", { hasText: "sh3.globex.example.com" })).not.toContainText("not verified");
  await expect(dialog.getByRole("checkbox").first()).toBeDisabled(); // already in globex-prod
  await expect(dialog.getByRole("button", { name: "Add 0 nodes" })).toBeDisabled();
  await dialog.getByRole("checkbox").nth(1).check();
  await dialog.getByRole("button", { name: "Add 1 node" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole("status").filter({ hasText: "Added 1 node." })).toBeVisible();
  expect(discover).toEqual([{ url: "https://sh1.globex.example.com:8089", token: "example-read-token-not-real", verify_tls: false }]);
  expect(confirm).toEqual([
    { entry_url: "https://sh1.globex.example.com:8089", nodes: [{ host: "sh3.globex.example.com", management_url: "https://sh3.globex.example.com:8089", roles: ["search_head", "shc_member"], verify_tls: true }], token: "example-read-token-not-real" },
  ]);
  await expect(page.locator("body")).not.toContainText("example-read-token-not-real");
});

const SECRET_LIKE = [/pmxt_/, /-----BEGIN/, /eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/, /example-new-token/];

for (const role of ["admin", "viewer"] as const) {
  test(`credentials tab: write-only, expiry warnings, role script; no secret in any response (${role})`, async ({ page }) => {
    await mockShell(page);
    await signedInAs(page, role);
    const bodies: string[] = [];
    page.on("response", async (r) => {
      if (r.url().includes("/api/engine/")) bodies.push(await r.text().catch(() => ""));
    });
    const puts = record(page, `/environments/globex-prod/nodes/${GLOBEX_NODES[1]!.id}/credentials/deploy_token`, "PUT");
    await page.goto("/environments/globex-prod/credentials");
    const table = page.getByRole("table", { name: "Credentials of globex-prod" });
    const rows = table.getByRole("row");
    await expect(rows.filter({ hasText: "sh1.globex.example.com" }).filter({ hasText: "Read token" })).toContainText("6 days left");
    await expect(rows.filter({ hasText: "sh1.globex.example.com" }).filter({ hasText: "Deploy token" })).toContainText("2 days left");
    await expect(rows.filter({ hasText: "sh2.globex.example.com" }).filter({ hasText: "Deploy token" })).toContainText("Not set");
    await expect(rows.filter({ hasText: "ds-hf1" }).filter({ hasText: "Read token" })).toContainText("No expiry read");

    await page.getByRole("button", { name: "Show the Splunk role script" }).click();
    const script = page.getByRole("region", { name: "Splunk role script" });
    await expect(script).toContainText("splunk add role parsemaxxing_read");
    await expect(page.getByRole("tabpanel")).toContainText("Warning: the read role can search only _internal");
    const scripts: string[] = [];
    page.on("request", (r) => {
      if (r.url().includes("/role-script")) scripts.push(new URL(r.url()).search);
    });
    await page.getByLabel("Indexes this account may search").fill("fw_main, proxy_*");
    await page.getByRole("button", { name: "Update the script" }).click();
    await expect(script).toContainText("# indexes: fw_main,proxy_*");
    await expect(page.getByRole("tabpanel")).not.toContainText("can search only _internal");
    await page.getByLabel("Include parsemaxxing_deploy (managed delivery)").check();
    await expect.poll(() => scripts.at(-1)).toBe("?deploy=true&indexes=fw_main%2Cproxy_*");
    await expect(page.getByRole("button", { name: "Copy" })).toBeVisible();

    if (role === "viewer") {
      await expect(table.getByRole("button")).toHaveCount(0);
    } else {
      await table.getByRole("button", { name: "Set… deploy token for sh2.globex.example.com" }).click();
      const dialog = page.getByRole("dialog", { name: "Deploy token for sh2.globex.example.com" });
      const input = dialog.getByLabel("New deploy token");
      await expect(input).toHaveValue("");
      await expect(input).toHaveAttribute("type", "password");
      await input.fill("example-new-token-value");
      await dialog.getByRole("button", { name: "Save deploy token" }).click();
      await expect(dialog).toBeHidden();
      expect(puts).toEqual([{ value: "example-new-token-value" }]);
      await table.getByRole("button", { name: "Set… deploy token for sh2.globex.example.com" }).click();
      await expect(page.getByRole("dialog").getByLabel("New deploy token")).toHaveValue("");
      await page.getByRole("dialog").getByRole("button", { name: "Cancel" }).click();
    }
    // Nothing secret-looking in any engine response, the DOM or an input.
    for (const b of bodies) for (const re of SECRET_LIKE) expect(b).not.toMatch(re);
    const html = await page.content();
    for (const re of SECRET_LIKE) expect(html).not.toMatch(re);
  });
}

test("clients and indexes: allowlist per customer, exceptions saved, a conflict is refused, unassigned HFs flagged", async ({ page }) => {
  await mockShell(page);
  let conflict = true;
  const puts = record(page, "/environments/msp-shared-1/customers/globex", "PUT", () =>
    conflict ? { status: 422, json: { error: { code: "invalid", message: "Index fw_initech matches both Globex and Initech.", request_id: "r422" } } } : { json: {} },
  );
  await page.goto("/environments/msp-shared-1/clients");
  // The engine refuses an HF or DS without a client in a shared environment: none is unassigned.
  await expect(page.getByRole("region", { name: "Unassigned nodes" })).toHaveCount(0);
  await expect(page.getByLabel("Index pattern")).toHaveValue("cus_<client>_*");
  await expect(page.getByRole("tabpanel")).toContainText("Globex → cus_globex_*");
  const globex = page.getByRole("region", { name: "Globex" });
  await expect(globex.getByRole("list", { name: "Index allowlist for Globex" })).toContainText("cus_globex_*");
  await expect(globex).toContainText("hf-globex.example.com");
  await globex.getByLabel(/Exceptions/).fill("fw_globex, fw_initech");
  await globex.getByRole("button", { name: "Save exceptions for Globex" }).click();
  await expect(globex.getByRole("alert")).toContainText("Index fw_initech matches both Globex and Initech.");
  conflict = false;
  await globex.getByLabel(/Exceptions/).fill("fw_globex, fw_globex2");
  await globex.getByRole("button", { name: "Save exceptions for Globex" }).click();
  await expect(globex.getByRole("status")).toContainText("Saved.");
  expect(puts.at(-1)).toEqual({ exceptions: ["fw_globex", "fw_globex2"] });
});

test("sandbox tab: versions side by side, other links as a count only, save sends the version", async ({ page }) => {
  await mockShell(page);
  const puts = record(page, "/environments/globex-prod", "PUT", () => ({ json: {} }));
  await page.goto("/environments/globex-prod/sandbox");
  const panel = page.getByRole("tabpanel");
  await expect(panel).toContainText("Every run for this environment is tested on lab. Testing never happens on production.");
  await expect(panel).toContainText("Also linked to 1 other environment.");
  await expect(panel).not.toContainText("msp-shared-1");
  await expect(page.getByRole("table", { name: "Versions side by side" })).toContainText("10.4.0");
  await expect(panel).toContainText("Splunk versions differ (major.minor)");
  await page.getByLabel("Make a version mismatch blocking (otherwise a warning)").check();
  await panel.getByRole("button", { name: "Save" }).click();
  await expect(panel.getByRole("status")).toContainText("Saved.");
  expect(puts).toEqual([{ sandbox_id: "lab", version_mismatch_blocking: true, expected_version: 1 }]);
});

test("data policy and history tabs are scoped to this environment", async ({ page }) => {
  await mockShell(page);
  const seen: string[] = [];
  page.on("request", (r) => {
    if (/settings\/(data_policy|history)/.test(r.url())) seen.push(new URL(r.url()).pathname + new URL(r.url()).search);
  });
  await page.goto("/environments/globex-prod/data-policy");
  await expect(page.getByRole("form", { name: "Model egress settings" })).toBeVisible();
  await page.getByRole("tab", { name: "History" }).click();
  await expect(page.getByRole("table", { name: "Settings history for globex-prod" })).toBeVisible();
  expect(seen).toContain("/api/engine/settings/data_policy?environment=globex-prod");
  expect(seen.some((s) => s.startsWith("/api/engine/settings/history?environment=globex-prod"))).toBe(true);
  expect(seen.some((s) => s.includes("all_scopes"))).toBe(false);
});

test("danger zone: removal needs the typed name, then returns to the list", async ({ page }) => {
  await mockShell(page);
  const deletes = record(page, "/environments/globex-prod", "DELETE");
  await page.goto("/environments/globex-prod/danger-zone");
  await expect(page.getByRole("link", { name: "New environment from this one" })).toHaveAttribute("href", "/environments/new?clone_from=globex-prod");
  await page.getByRole("button", { name: "Remove environment…" }).click();
  const dialog = page.getByRole("alertdialog", { name: "Remove globex-prod?" });
  await expect(dialog.getByRole("group", { name: "Context" })).toHaveText(/Globex ·\s*globex-prod ·\s*Production\s*·\s*Dedicated/);
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  const confirm = dialog.getByRole("button", { name: "Remove globex-prod" });
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel(/Type globex-prod to confirm/).fill("globex-pro");
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel(/Type globex-prod to confirm/).fill("globex-prod");
  await confirm.click();
  await expect(page).toHaveURL(/\/environments$/);
  expect(deletes).toHaveLength(1);
});

test("add-environment wizard by keyboard: create, resume on reload, discover, test, finish; another environment never shows", async ({ page }) => {
  await mockShell(page);
  const nodes: object[] = [];
  let tested = false;
  const detail = () => ({ ...env("initech-prod", { customer_id: "initech", node_count: nodes.length, health: tested ? "ok" : "untested" }), nodes, linked: [] });
  const creates = record(page, "/environments", "POST", () => ({ json: detail() }));
  await page.route("**/api/engine/environments/initech-prod", (r) => (r.request().method() === "GET" ? r.fulfill({ json: detail() }) : r.fallback()));
  record(page, "/environments/initech-prod/discover", "POST", () => ({
    json: { proposals: [{ host: "sh1.initech.example.com", management_url: "https://sh1.initech.example.com:8089", roles: ["search_head"], source: "this node" }] },
  }));
  record(page, "/environments/initech-prod/discover/confirm", "POST", (b) => {
    for (const n of b.nodes as { host: string; roles: string[] }[]) nodes.push(node(String(40 + nodes.length), n.host, n.roles, { last_check: null, last_checked_at: null }));
    return { json: {} };
  });
  record(page, "/environments/initech-prod/test", "POST", () => {
    tested = true;
    for (const n of nodes as { last_check: unknown }[]) n.last_check = { ok: true, steps: [] };
    return { json: {} };
  });

  await page.goto("/environments/new");
  await expect(page.getByRole("heading", { name: "Step 1 of 5: Type and customer" })).toBeVisible();
  await tabTo(page, page.getByLabel("Name", { exact: true }));
  await page.keyboard.type("initech-prod");
  await tabTo(page, page.getByLabel("Customer", { exact: true }).last());
  await page.getByLabel("Customer", { exact: true }).last().selectOption("initech");
  await page.getByLabel("Sandbox", { exact: true }).selectOption("lab");
  await expect(page.getByText("Creating: initech-prod · Initech · Production · Dedicated")).toBeVisible();
  await tabTo(page, page.getByRole("button", { name: "Continue" }));
  await page.keyboard.press("Enter");

  await expect(page.getByRole("heading", { name: "Step 2 of 5: How Parsemaxxing connects" })).toBeVisible();
  await tabTo(page, page.getByRole("button", { name: "Create and continue" }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Step 3 of 5: Entry search head and nodes" })).toBeVisible();
  expect(creates).toEqual([{ id: "initech-prod", name: "initech-prod", kind: "production", model: "dedicated", customer_id: "initech", sandbox_id: "lab", delivery_mode: "handoff", connected: true, index_pattern: null }]);
  await expect(page).toHaveURL(/\/environments\/new\?setup=initech-prod&step=nodes$/);

  await page.reload();
  await expect(page.getByRole("heading", { name: "Step 3 of 5: Entry search head and nodes" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Continue" })).toBeDisabled();
  await tabTo(page, page.getByLabel("Search head URL"));
  await page.keyboard.type("https://sh1.initech.example.com:8089");
  await tabTo(page, page.getByLabel("Read token (parsemaxxing_read)"));
  await page.keyboard.type("example-read-token-not-real");
  await tabTo(page, page.getByRole("button", { name: "Discover nodes" }));
  await page.keyboard.press("Enter");
  await tabTo(page, page.getByRole("checkbox", { name: /sh1\.initech\.example\.com/ }));
  await page.keyboard.press("Space");
  await tabTo(page, page.getByRole("button", { name: "Add 1 node" }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("main")).toContainText("sh1.initech.example.com (Search head)");
  await tabTo(page, page.getByRole("button", { name: "Continue" }));
  await page.keyboard.press("Enter");

  await expect(page.getByRole("heading", { name: "Step 4 of 5: Run all tests" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Finish" })).toBeDisabled();
  await tabTo(page, page.getByRole("button", { name: "Run all tests on initech-prod" }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("list", { name: "Test results" })).toContainText("Passed");
  await tabTo(page, page.getByRole("button", { name: "Finish" }));
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/environments\/initech-prod\/overview(\?|$)/);
});

test("the wizard never shows another environment's hosts or values", async ({ page }) => {
  await mockShell(page);
  await page.goto("/environments/new");
  await expect(page.getByRole("heading", { name: /Step 1 of/ })).toBeVisible();
  const html = (await page.locator("main").textContent()) ?? "";
  for (const n of GLOBEX_NODES) expect(html).not.toContain(n.host);
  expect(html).not.toContain("sh2.globex.example.com: TLS");
  // Sandboxes are shared resources (D1): they are offered by name and version.
  await expect(page.getByLabel("Sandbox", { exact: true }).locator("option")).toHaveText(["Choose a sandbox", "lab (Splunk 10.2.1, CIM 6.3.0)"]);
});

test("the wizard: shared environments need customers and a <client> pattern; handoff-only skips tests", async ({ page }) => {
  await mockShell(page);
  const creates = record(page, "/environments", "POST", () => ({ json: {} }));
  const links = record(page, "/environments/msp-2/customers/globex", "PUT");
  await page.route("**/api/engine/environments/msp-2", (r) =>
    r.fulfill({ json: { ...env("msp-2", { model: "msp_shared", customer_id: null, customers: ["globex"], connected: false, health: "offline", index_pattern: "cus_<client>_*" }), nodes: [], linked: [] } }),
  );
  await page.goto("/environments/new");
  await page.getByLabel("Name", { exact: true }).fill("msp-2");
  await page.getByLabel("Shared (MSSP)").check();
  await page.getByLabel("Index naming convention").fill("cus_*");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("main")).toContainText("Tick at least one customer.");
  await expect(page.getByRole("main")).toContainText("The pattern must contain <client>");
  await expect(page.getByRole("main")).toContainText("Pick the sandbox");
  await page.getByRole("checkbox", { name: "Globex" }).check();
  await page.getByLabel("Index naming convention").fill("cus_<client>_*");
  await page.getByLabel("Sandbox", { exact: true }).selectOption("lab");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel(/^Handoff only/).check();
  await page.getByRole("button", { name: "Create and continue" }).click();
  await expect(page.getByRole("heading", { name: "Step 3 of 6: Enter topology and versions" })).toBeVisible();
  expect(creates[0]).toMatchObject({ id: "msp-2", model: "msp_shared", customer_id: null, connected: false, index_pattern: "cus_<client>_*" });
  expect(links).toEqual([{ exceptions: [] }]);
  await expect(page.getByLabel("Search head URL")).toHaveCount(0);
  await expect(page.getByLabel("Splunk Enterprise version")).toBeVisible();
});

test("the wizard is for admins", async ({ page }) => {
  await mockShell(page);
  await signedInAs(page, "viewer");
  await page.goto("/environments/new");
  await expect(page.getByRole("main")).toContainText("Adding an environment is for admins.");
  await expect(page.getByLabel("Name", { exact: true })).toHaveCount(0);
});

for (const width of [1280, 900]) {
  test(`environment pages hold their layout at ${width} px`, async ({ page }) => {
    await mockShell(page);
    await page.setViewportSize({ width, height: 900 });
    for (const path of ["/environments", "/environments/globex-prod/connection", "/environments/globex-prod/credentials", "/environments/new"]) {
      await page.goto(path);
      await expect(page.locator("main h1")).toBeVisible();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, path).toBeLessThanOrEqual(0);
    }
    if (width < 1024) {
      await page.getByRole("button", { name: "Menu" }).click();
      await expect(page.getByRole("dialog", { name: "Main menu" }).getByRole("link", { name: "Environments" })).toHaveAttribute("aria-current", "page");
    }
  });
}

test("an unknown tab says so and shows no other environment's nodes", async ({ page }) => {
  await mockShell(page);
  await page.goto("/environments/lab/sandbox"); // a sandbox has no Sandbox tab
  await expect(page.getByRole("tabpanel")).toContainText("This environment has no such tab.");
  await expect(page.locator("main")).not.toContainText("sh1.globex.example.com");
});

test("lab's node is virtual: no node writes or tests here, they point to Settings, Sandbox Splunk", async ({ page }) => {
  await mockShell(page);
  await page.goto("/environments");
  await expect(page.getByRole("listitem", { name: "lab" }).getByRole("button", { name: /Test connection/ })).toHaveCount(0);
  await page.goto("/environments/lab/connection");
  const panel = page.getByRole("tabpanel");
  await expect(panel.getByRole("link", { name: "Settings, Sandbox Splunk" })).toHaveAttribute("href", "/settings/sandbox");
  await expect(panel.getByRole("table")).toContainText("splunk.example.com");
  await expect(panel.getByRole("button", { name: /^(Test|Run all tests|Re-discover|Add node|Edit|Remove node|Details)/ })).toHaveCount(0);
  await page.goto("/environments/lab/credentials");
  await page.route(/\/api\/engine\/environments\/lab\/credentials$/, (r) =>
    r.fulfill({ json: { credentials: [{ node_id: "settings", host: "splunk.example.com", kind: "search_token", set: true, updated_at: "2026-11-30T09:00:00+00:00", expires_at: null, days_left: null, last_verified_at: null }] } }),
  );
  await page.reload();
  const table = page.getByRole("table", { name: "Credentials of lab" });
  await expect(table.getByRole("row").filter({ hasText: "Read token" })).toContainText("Set");
  await expect(table.getByRole("button")).toHaveCount(0);
  await expect(table.getByRole("link", { name: /Change on Settings, Sandbox Splunk/ }).first()).toHaveAttribute("href", "/settings/sandbox");
  await page.goto("/environments/lab/danger-zone");
  await expect(page.getByRole("tabpanel")).toContainText("The sandbox lab can't be removed");
  await expect(page.getByRole("button", { name: /Remove environment/ })).toHaveCount(0);
});

test("new run: an optional customer from GET /customers goes in the upload form (appsec P17-H2)", async ({ page }) => {
  await mockShell(page);
  const forms: string[] = [];
  await page.route("**/api/engine/uploads", (r) => {
    forms.push(r.request().postData() ?? "");
    return r.fulfill({ status: 201, json: { job: "e2e00001", duplicate: false, events: 300, estimated_tokens: 50000 } });
  });
  await page.goto("/runs");
  for (const pick of ["initech", ""]) {
    await page.getByRole("button", { name: "New run" }).click();
    const sheet = page.getByRole("dialog", { name: "New run" });
    await sheet.getByLabel("Log file").setInputFiles({ name: "a.log", mimeType: "text/plain", buffer: Buffer.from("x\n".repeat(60)) });
    const customer = sheet.getByLabel("Customer", { exact: true });
    await expect(customer.locator("option")).toHaveText(["No customer", "Globex", "Initech"]);
    await customer.selectOption(pick);
    await sheet.getByRole("button", { name: "Start run" }).click();
    await expect(sheet).toBeHidden();
  }
  expect(forms[0]).toMatch(/name="customer"\r\n\r\ninitech\r\n/);
  expect(forms[1]).not.toContain('name="customer"');
});

test("role script on a shared environment uses the customers' allowlists, with no indexes input", async ({ page }) => {
  await mockShell(page);
  await page.goto("/environments/msp-shared-1/credentials");
  await page.getByRole("button", { name: "Show the Splunk role script" }).click();
  await expect(page.getByRole("tabpanel")).toContainText("each customer's index allowlist");
  await expect(page.getByLabel("Indexes this account may search")).toHaveCount(0);
});

test("the wizard resumes only from ?setup=; ?env= is the switcher's filter, and a set-up environment opens its Overview", async ({ page }) => {
  await mockShell(page);
  await page.goto("/environments/new?env=globex-prod&step=nodes");
  await expect(page.getByRole("heading", { name: "Step 1 of 5: Type and customer" })).toBeVisible();
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("");
  await expect(page.locator("main")).not.toContainText("sh1.globex.example.com");
  // Every node test passed: nothing to resume.
  await page.route("**/api/engine/environments/done-prod", (r) =>
    r.fulfill({ json: { ...env("done-prod"), nodes: [node("50", "sh1.done.example.com", ["search_head"])], linked: [] } }),
  );
  await page.goto("/environments/new?setup=done-prod&step=nodes");
  await expect(page).toHaveURL(/\/environments\/done-prod\/overview(\?|$)/);
});
