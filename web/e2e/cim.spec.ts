import type { Page } from "@playwright/test";

import { CIM_DETAILS, CIM_ENVS, IMG, mockCim, mockCimRun, SCRIPT } from "./cim-fixtures";
import { expect, signedInAs, test } from "./fixtures";
import { mockEnvironments, mockShell } from "./shell-fixtures";

// Phase 17c screens (docs/ux/screens-cim.md "Acceptance"); the engine is mocked.

async function setup(page: Page, role: "admin" | "viewer" = "admin", opts: Parameters<typeof mockCim>[1] = {}) {
  await mockShell(page);
  await mockEnvironments(page, { environments: CIM_ENVS, details: CIM_DETAILS });
  const m = await mockCim(page, opts);
  await signedInAs(page, role);
  return m;
}
const file = (name: string) => ({ name, mimeType: "application/gzip", buffer: Buffer.from(`synthetic ${name}`) });
function watchDialogs(page: Page): string[] {
  const seen: string[] = [];
  page.on("dialog", (d) => (seen.push(d.message()), void d.dismiss()));
  return seen;
}

// --- CIM library, version page, model view -------------------------------------------------------

test("CIM library: Missing first, upload note and range, refusals, a valid upload unblocks", async ({ page }) => {
  const m = await setup(page);
  await page.goto("/environments/cim-library");
  await expect(page.getByRole("link", { name: "CIM library" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByText("Not filtered by customer")).toBeVisible();
  const table = page.getByRole("table", { name: "CIM library" });
  const rows = table.locator("tbody tr");
  await expect(rows.nth(0)).toContainText("8.6.0");
  await expect(rows.nth(0)).toContainText("Missing");
  await expect(rows.nth(0)).toContainText("initech-prod");
  await expect(rows.nth(1)).toContainText("8.5.1");
  await expect(rows.nth(2)).toContainText("6.3.0");
  await expect(rows.nth(1)).toContainText("lab (sandbox)");
  await expect(page.getByRole("status").filter({ hasText: "CIM work is blocked for 1 environment." })).toContainText("initech-prod runs Splunk_SA_CIM 8.6.0");
  await expect(rows.nth(0).getByRole("link", { name: /Splunkbase page.*opens in a new tab/ })).toHaveAttribute("target", "_blank");

  // The dialog says what is stored and the accepted range before a file is chosen.
  await page.getByRole("button", { name: "Upload Splunk_SA_CIM…", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Upload Splunk_SA_CIM" });
  await expect(dialog).toContainText("Parsemaxxing never ships, fetches or shares this package");
  await expect(dialog).toContainText("6.3.0 or later and below 9.0.0");
  await expect(dialog.getByRole("button", { name: "Upload" })).toBeDisabled();

  for (const [name, why] of [["traversal.tgz", "points outside the package"], ["link.tgz", "link or device file"], ["old-5.3.0.tgz", "outside the accepted range"]]) {
    await dialog.getByLabel("Package file").setInputFiles(file(name!));
    await dialog.getByRole("button", { name: "Upload" }).click();
    const alert = dialog.getByRole("alert");
    await expect(alert).toContainText("Splunk_SA_CIM wasn't added.");
    await expect(alert).toContainText(why!);
    await expect(alert).toBeFocused();
  }
  // The optional Splunkbase checksum: malformed blocks Upload; a mismatch is refused by the engine.
  await dialog.getByLabel("Splunkbase checksum (optional)").fill("abc");
  await expect(dialog.getByRole("button", { name: "Upload" })).toBeDisabled();
  await expect(dialog).toContainText("Use the 64-character SHA-256");
  await dialog.getByLabel("Splunkbase checksum (optional)").fill("A".repeat(64));
  await dialog.getByLabel("Package file").setInputFiles(file("mismatch.tgz"));
  await dialog.getByRole("button", { name: "Upload" }).click();
  await expect(dialog.getByRole("alert")).toContainText("doesn't match the Splunkbase checksum");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(rows).toHaveCount(3); // unchanged

  // From the Missing row: the expected version, then success and the row becomes Uploaded.
  await rows.nth(0).getByRole("button", { name: "Upload Splunk_SA_CIM 8.6.0…" }).click();
  await expect(dialog).toContainText("Expected version: 8.6.0 (installed in initech-prod)");
  await dialog.getByLabel("Package file").setInputFiles(file("cim-8.6.0.tgz"));
  await dialog.getByRole("button", { name: "Upload" }).click();
  await expect(dialog.getByRole("heading", { name: "Splunk_SA_CIM 8.6.0 added." })).toBeFocused();
  await expect(dialog).toContainText("initech-prod can run CIM work again.");
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(rows.nth(0)).toContainText("Uploaded");
  await expect(table).not.toContainText("Missing");
  expect(m.uploads).toEqual(["traversal.tgz", "link.tgz", "old-5.3.0.tgz", "mismatch.tgz", "cim-8.6.0.tgz"]);
});

test("CIM version page and model view: hash, models, isolation of names, escaped text, datasets", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await setup(page);
  await page.goto("/environments/cim-library/8.5.1");
  await expect(page.getByRole("heading", { name: "Splunk_SA_CIM 8.5.1", level: 1 })).toBeVisible();
  await expect(page.getByRole("main")).toContainText("c".repeat(64));
  await expect(page.getByRole("table", { name: "Data models in Splunk_SA_CIM 8.5.1" }).locator("tbody tr")).toHaveCount(26);
  const modified = page.getByText(/^Modified in 1 environment$/);
  await expect(modified).toBeVisible();
  await expect(modified).not.toContainText("globex-prod");
  await expect(page.getByRole("main")).toContainText(IMG);
  await page.getByLabel("Filter data models").fill("zzz");
  await expect(page.getByRole("main")).toContainText('No data model matches "zzz".');
  await expect(page).toHaveURL(/\?q=zzz/);
  await page.getByRole("button", { name: "Clear filter" }).click();

  await page.goto("/environments/cim-library/8.5.1/models/Authentication?dataset=Failed_Authentication");
  const nav = page.getByRole("navigation", { name: "Datasets in Authentication" });
  await expect(nav.getByRole("link", { name: "Failed_Authentication" })).toHaveAttribute("aria-current", "true");
  await expect(page.getByRole("heading", { name: "Failed_Authentication", level: 2 })).toBeVisible();
  await expect(page.getByRole("main")).toContainText("action=failure");
  await expect(page.getByRole("main")).toContainText("from All_Authentication");
  await expect(page.getByRole("table", { name: "Fields of Failed_Authentication" })).toContainText("reason");
  await page.getByRole("button", { name: "Show", exact: true }).click();
  const inherited = page.getByRole("table", { name: "Fields Failed_Authentication inherits" });
  await inherited.getByRole("button", { name: "+4 more" }).click();
  await expect(inherited).toContainText("challenged");

  await nav.getByRole("link", { name: "All_Authentication" }).click();
  await expect(page.getByRole("table", { name: "Fields of All_Authentication" })).toContainText(IMG);
  expect(dialogs).toEqual([]);
  expect(await page.locator("main img, main script").count()).toBe(0);

  await page.goto("/environments/cim-library/7.9.9");
  await expect(page.getByRole("main")).toContainText("Splunk_SA_CIM 7.9.9 isn't in the library.");
});

test("CIM library and spec bundles as a viewer: everything readable, every upload Admin only", async ({ page }) => {
  const m = await setup(page, "viewer");
  const posts: string[] = [];
  page.on("request", (r) => r.method() !== "GET" && posts.push(r.url()));
  await page.goto("/environments/cim-library");
  await expect(page.getByRole("table", { name: "CIM library" })).toContainText("8.5.1");
  for (const name of ["Upload Splunk_SA_CIM…", "Upload Splunk_SA_CIM 8.6.0…"]) {
    const b = page.getByRole("button", { name, exact: true });
    await expect(b).toHaveAttribute("aria-disabled", "true");
    await expect(b).toHaveAccessibleDescription("Admin only");
    await b.click({ force: true }); // aria-disabled: the click does nothing
  }
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.goto("/environments/spec-bundles");
  for (const name of ["Upload spec bundle…", "Collect from lab", "Upload spec bundle for 10.4.2…"]) {
    const b = page.getByRole("button", { name, exact: true });
    await expect(b).toHaveAttribute("aria-disabled", "true");
    await expect(b).toHaveAccessibleDescription("Admin only");
    await b.click({ force: true }); // aria-disabled: the click does nothing
  }
  expect(posts).toEqual([]);
  expect(m.uploads).toEqual([]);
});

// --- Spec bundles ----------------------------------------------------------------------------------

test("spec bundles: Missing row, the exact command, refusal, version mismatch, collect", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const m = await setup(page);
  await page.goto("/environments/spec-bundles");
  await expect(page.getByRole("link", { name: "Spec bundles" })).toHaveAttribute("aria-current", "page");
  const rows = page.getByRole("table", { name: "Spec bundles" }).locator("tbody tr");
  await expect(rows.nth(0)).toContainText("10.4.2");
  await expect(rows.nth(0)).toContainText("Missing: key check skipped");
  await expect(rows.nth(0)).toContainText("initech-prod");
  await expect(rows.nth(0)).toContainText("globex-offline");
  await expect(rows.nth(1)).toContainText("10.6.1");
  await expect(rows.nth(1)).toContainText("Collected from lab");
  await rows.nth(1).getByRole("button", { name: /settings from 2 spec files/ }).click();
  await expect(page.getByRole("list", { name: "Spec files for Splunk 10.6.1" })).toContainText("props.conf.spec: 1,200 settings, 3 deprecated");

  await page.getByRole("button", { name: "Upload spec bundle…", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Upload spec bundle" });
  const cmd = "tar czf specs.tgz -C $SPLUNK_HOME/etc system/README system/default/props.conf splunk.version";
  await expect(dialog).toContainText(cmd);
  await dialog.getByRole("button", { name: "Copy command" }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(cmd);
  await dialog.getByLabel("Spec bundle file").setInputFiles(file("specs-9.4.2.tgz"));
  await dialog.getByRole("button", { name: "Upload" }).click();
  await expect(dialog.getByRole("alert")).toContainText("The spec bundle wasn't added.");
  await expect(dialog.getByRole("alert")).toContainText("not supported");
  await dialog.getByRole("button", { name: "Cancel" }).click();

  // From the 10.4.2 row, a 10.6.1 bundle: the mismatch is named.
  await rows.nth(0).getByRole("button", { name: "Upload spec bundle for 10.4.2…" }).click();
  const row = page.getByRole("dialog", { name: "Upload spec bundle for Splunk 10.4.2" });
  await row.getByLabel("Spec bundle file").setInputFiles(file("specs-10.6.1.tgz"));
  await row.getByRole("button", { name: "Upload" }).click();
  // Refused before saving (409 version_mismatch); the admin confirms, the upload is sent again.
  await expect(row.getByRole("alert")).toContainText("This bundle is for Splunk 10.6.1; globex-offline and initech-prod run 10.4.2. Nothing is saved yet.");
  await row.getByRole("button", { name: "Save it for 10.6.1" }).click();
  await expect(row.getByRole("heading", { name: /Splunk 10.6.1/ })).toBeVisible();
  await row.getByRole("button", { name: "Done" }).click();
  expect(m.uploads.filter((u) => u === "specs-10.6.1.tgz")).toHaveLength(2);

  await page.getByRole("button", { name: "Collect from lab" }).click();
  await expect(page.getByRole("status").filter({ hasText: "already has a spec bundle" })).toContainText("lab's Splunk 10.6.1 already has a spec bundle. Nothing changed.");
});

test("spec bundles: the missing mount says how to fix it", async ({ page }) => {
  await setup(page, "admin", { mountMissing: true });
  await page.goto("/environments/spec-bundles");
  await page.getByRole("button", { name: "Collect from lab" }).click();
  const alert = page.getByRole("alert").filter({ hasText: "Couldn't collect from lab." });
  await expect(alert).toBeVisible();
  await expect(alert).toContainText("the read-only mount isn't set up");
  await expect(alert).toContainText("See docs/setup.md, Spec bundles, or upload a bundle instead.");
});

// --- CIM and versions tab --------------------------------------------------------------------------

test("CIM and versions: blocked environment, problem mark, Splunk versions", async ({ page }) => {
  await setup(page);
  await page.goto("/environments/initech-prod/cim");
  await expect(page.getByRole("tab", { name: /CIM and versions/ })).toHaveText(/CIM and versions, 2 problems/);
  const panel = page.getByRole("region", { name: "CIM", exact: true });
  await expect(panel).toContainText("Upload Splunk_SA_CIM 8.6.0, the version installed in initech-prod");
  await expect(panel).toContainText("CIM work blocked");
  await expect(panel.getByRole("button", { name: "Upload Splunk_SA_CIM 8.6.0…" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Splunk versions in initech-prod" })).toContainText("Missing: key check skipped");
  await expect(page.getByRole("region", { name: "Local changes to data models" })).toContainText("Checked once Splunk_SA_CIM 8.6.0 is in the library.");
});

test("CIM and versions: local changes, differences as text, choosing the environment's definitions", async ({ page }) => {
  const m = await setup(page);
  await page.goto("/environments/globex-prod/cim");
  await expect(page.getByRole("region", { name: "CIM", exact: true })).toContainText("Matches the library");
  const local = page.getByRole("region", { name: "Local changes to data models" });
  const table = local.getByRole("table", { name: "Data models in globex-prod compared with Splunk_SA_CIM 8.5.1" });
  await expect(table.locator("tbody tr")).toHaveCount(2);
  await expect(table.getByRole("row", { name: /Authentication/ })).toContainText("Modified in this environment");
  await expect(table.getByRole("row", { name: /Change/ })).toContainText("never treated as the same");
  await expect(local.getByRole("button", { name: "Show 24 unchanged models" })).toBeVisible();
  const show = table.getByRole("button", { name: /differences in Authentication/ });
  await show.click();
  await expect(show).toHaveAttribute("aria-expanded", "true");
  const diff = page.getByRole("region", { name: "Differences in Authentication" });
  await expect(diff).toContainText("src_user_role");
  for (const line of await diff.getByRole("listitem").allTextContents()) expect(line).not.toMatch(/^\s*[+-]/);

  // Isolation: nothing of another environment on this page.
  const text = await page.getByRole("tabpanel").innerText();
  expect(text).not.toContain("initech.example.com");
  expect(text).not.toContain("initech-prod");

  await local.getByLabel(/globex-prod's definitions/).check();
  await local.getByRole("button", { name: "Save choice…" }).click();
  const dialog = page.getByRole("alertdialog", { name: "Use globex-prod's data model definitions?" });
  await expect(dialog).toContainText("Globex");
  await expect(dialog).toContainText("globex-prod");
  await expect(dialog).toContainText("Production");
  await expect(dialog).toContainText("Authentication");
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await dialog.getByRole("button", { name: "Use globex-prod's definitions" }).click();
  expect(m.puts).toEqual([{ use_modified: true }]);
  await page.reload();
  await expect(page.getByRole("region", { name: "Local changes to data models" }).getByLabel(/globex-prod's definitions/)).toBeChecked();
});

test("CIM and versions: handoff-only environment and installing CIM on the sandbox", async ({ page }) => {
  const m = await setup(page);
  await page.goto("/environments/globex-offline/cim");
  const panel = page.getByRole("region", { name: "CIM", exact: true });
  await expect(panel.getByRole("button", { name: /Refresh/ })).toHaveCount(0);
  await expect(panel).toContainText("has no connection");
  await panel.getByRole("button", { name: "Edit installed version" }).click();
  await panel.getByLabel("Installed CIM version").fill("8.5");
  await panel.getByRole("button", { name: "Save" }).click();
  await expect(panel.getByRole("alert")).toContainText("Use x.y.z");
  expect(m.puts).toEqual([]);

  await page.goto("/environments/globex-offline/sandbox");
  await page.getByRole("button", { name: "Install CIM 6.3.0 on lab…" }).click();
  const dialog = page.getByRole("alertdialog", { name: "Install Splunk_SA_CIM 6.3.0 on lab?" });
  await expect(dialog).toContainText("Sandbox");
  await expect(dialog).toContainText("No production environment is touched");
  await expect(dialog).toContainText("globex-prod, initech-prod, globex-offline");
  await expect(dialog).toContainText("b".repeat(64));
  await expect(dialog).toContainText("This package's code runs on the sandbox.");
  const go = dialog.getByRole("button", { name: "Install CIM 6.3.0 on lab" });
  await expect(go).toBeDisabled();
  await dialog.getByLabel(/matches the checksum Splunkbase publishes/).check();
  await go.click();
  await expect(page.getByRole("status").filter({ hasText: "now runs" })).toContainText("lab now runs Splunk_SA_CIM 6.3.0.");
  expect(m.installs).toEqual([{ environment: "globex-offline", version: "6.3.0", confirm_sha256: "b".repeat(64) }]);

  await page.goto("/environments/initech-prod/sandbox");
  const blocked = page.getByRole("button", { name: "Install CIM 8.6.0 on lab…" });
  await expect(blocked).toHaveAttribute("aria-disabled", "true");
  await expect(blocked).toHaveAccessibleDescription("Upload Splunk_SA_CIM 8.6.0 first");
});

test("CIM and versions: the sandbox picks a version and lists linked environments", async ({ page }) => {
  const m = await setup(page);
  await page.goto("/environments/lab/cim");
  const linked = page.getByRole("table", { name: "CIM versions of environments linked to lab" });
  await expect(linked.getByRole("row", { name: /initech-prod/ })).toContainText("Differs from lab");
  await expect(linked.getByRole("row", { name: /globex-prod/ })).toContainText("Same as lab");
  await page.getByRole("button", { name: "Install a CIM version on lab…" }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog.getByRole("button", { name: "Install CIM" })).toBeDisabled();
  await dialog.getByLabel("Version").selectOption("6.3.0");
  await expect(dialog).toContainText("including runs for globex-prod, initech-prod, globex-offline (linked)");
  // A different version means a different hash: the checksum box is cleared.
  const box = dialog.getByLabel(/matches the checksum Splunkbase publishes/);
  await box.check();
  await dialog.getByLabel("Version").selectOption("8.5.1");
  await expect(box).not.toBeChecked();
  await expect(dialog.getByRole("button", { name: "Install CIM 8.5.1 on lab" })).toBeDisabled();
  await dialog.getByLabel("Version").selectOption("6.3.0");
  await box.check();
  await dialog.getByRole("button", { name: "Install CIM 6.3.0 on lab" }).click();
  expect(m.installs).toEqual([{ environment: "lab", version: "6.3.0", confirm_sha256: "b".repeat(64) }]);
});

test("CIM and versions as a viewer: values readable, every action Admin only", async ({ page }) => {
  const m = await setup(page, "viewer");
  await page.goto("/environments/globex-prod/cim");
  await expect(page.getByRole("region", { name: "CIM", exact: true })).toContainText("Splunk_SA_CIM 8.5.1");
  for (const name of ["Refresh from globex-prod", "Save choice…"]) {
    const b = page.getByRole("button", { name, exact: true });
    await expect(b).toHaveAttribute("aria-disabled", "true");
    await expect(b).toHaveAccessibleDescription("Admin only");
  }
  await expect(page.getByLabel(/globex-prod's definitions/)).toBeDisabled();
  await expect(page.getByRole("region", { name: "Local changes to data models" })).toContainText("Current: package definitions.");
  await page.goto("/environments/globex-offline/cim");
  await expect(page.getByRole("button", { name: "Edit installed version" })).toHaveAttribute("aria-disabled", "true");
  await page.goto("/environments/globex-offline/sandbox");
  const install = page.getByRole("button", { name: "Install CIM 6.3.0 on lab…" });
  await expect(install).toHaveAttribute("aria-disabled", "true");
  await install.click({ force: true });
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  expect(m.puts).toEqual([]);
  expect(m.installs).toEqual([]);
});

// --- Profile review --------------------------------------------------------------------------------

test("profile review: a disagreement needs a pick; the POST carries the format", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await setup(page);
  await mockCimRun(page, "5b7e0d14");
  const posts: Record<string, unknown>[] = [];
  await page.route("**/api/engine/runs/5b7e0d14/profile", (r) => (posts.push(JSON.parse(r.request().postData() || "{}")), r.fulfill({ json: { job: "5b7e0d14", status: "queued" } })));
  await page.goto("/runs/5b7e0d14");
  const check = page.getByRole("region", { name: "Format check" });
  await expect(check).toContainText("Disagree: pick one");
  await expect(check).toContainText("Code detected CEF; the Profiler says key=value.");
  await expect(check).toContainText('40 of 40 lines start with "CEF:0|"');
  await expect(check).toContainText("<b>x</b>");
  expect(await page.locator("main b").count()).toBe(0);
  const confirm = page.getByRole("button", { name: "Confirm profile" });
  await expect(confirm).toBeDisabled();
  await expect(confirm).toHaveAccessibleDescription("Pick a format in Format check first.");
  await check.getByLabel(/CEF - detected by code/).check();
  await expect(check).toContainText("You changed this.");
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0]).toMatchObject({ format: "cef" });
  await expect(page.getByRole("main")).not.toContainText("CIM targets");
  expect(dialogs).toEqual([]);
});

test("profile review: agreement, encoding and the time source", async ({ page }) => {
  await setup(page);
  await mockCimRun(page, "8d02aa71");
  await page.goto("/runs/8d02aa71");
  const check = page.getByRole("region", { name: "Format check" });
  await expect(check).toContainText("Agree");
  await expect(check).toContainText("Syslog with a CEF payload");
  await expect(check).toContainText("UTF-16LE (byte order mark found)");
  const time = page.getByRole("group", { name: "Event time comes from" });
  await expect(time.getByLabel(/The payload's own time \(rt=\) \(Profiler's choice\)/)).toBeChecked();
  await expect(page.getByRole("main")).not.toContainText("CIM targets");
  await check.getByRole("button", { name: "Show detection evidence" }).click();
  await expect(check).toContainText("byte order mark FF FE");
});

test("profile review: header lines are a correction from 0 to 10", async ({ page }) => {
  await setup(page);
  await mockCimRun(page, "c5v0aa01");
  const posts: Record<string, unknown>[] = [];
  await page.route("**/api/engine/runs/c5v0aa01/profile", (r) => (posts.push(JSON.parse(r.request().postData() || "{}")), r.fulfill({ json: { job: "c5v0aa01", status: "queued" } })));
  await page.goto("/runs/c5v0aa01");
  const headers = page.getByLabel("Header lines");
  await expect(headers).toHaveValue("1");
  await headers.fill("11");
  await expect(page.getByRole("main")).toContainText("Use a whole number from 0 to 10.");
  await expect(page.getByRole("button", { name: "Confirm profile" })).toBeDisabled();
  await headers.fill("2");
  await expect(page.getByRole("main")).toContainText("You changed this. The Profiler said 1.");
  await page.getByRole("button", { name: "Confirm profile" }).click();
  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0]).toMatchObject({ header_lines: 2 });
});

// --- Approval report -------------------------------------------------------------------------------

test("approval report: data model selection with flags, cards, field plan and rejected models", async ({ page }) => {
  const dialogs = watchDialogs(page);
  await setup(page);
  await mockCimRun(page, "3f9a21c0");
  await page.goto("/runs/3f9a21c0?phase=approval");
  const heading = page.locator("#data-model-selection");
  await expect(heading).toHaveText("Data model selection");
  await expect(heading).toHaveAttribute("id", "data-model-selection");
  const section = page.getByRole("region", { name: "Data model selection" });
  await expect(section).toContainText("Splunk_SA_CIM 8.5.1 (package definitions, from the library)");
  const flagged = section.getByRole("list", { name: "Choices code flagged" });
  await expect(flagged).toContainText("The choice for ips (Intrusion_Detection) cites fields the fit score could not see");
  const flags = section.getByRole("list", { name: "Flags" });
  await expect(flags).toContainText("re-run once");
  await expect(flags).toContainText(/reset.*action.*\(12 events\)/);
  // Flags come before the first category card.
  const order = await section.evaluate((s) => {
    const f = s.querySelector('[aria-label="Choices code flagged"]')!;
    const a = s.querySelector("article")!;
    return Boolean(f.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING);
  });
  expect(order).toBe(true);
  const traffic = section.getByRole("article", { name: "traffic" });
  await expect(traffic.getByRole("meter")).toHaveAttribute("aria-valuetext", /0\.86/);
  await expect(traffic).toContainText(SCRIPT);
  await expect(traffic).toContainText("CIM checks passed 14 of 14");
  const rejected = traffic.getByRole("table", { name: "Rejected alternatives for traffic" });
  await expect(rejected).toContainText("Web");
  await expect(rejected).toContainText("0.22");
  await expect(rejected).toContainText("Network_Sessions");
  await expect(rejected).toContainText("0.35");
  await expect(rejected).toContainText("No URL-shaped field");
  await traffic.getByRole("button", { name: "Show field plan (3 fields)" }).click();
  const plan = traffic.getByRole("table", { name: "Field plan for traffic, Network_Traffic" });
  await expect(plan.getByRole("row", { name: /dest_port/ })).toContainText("dstport");
  await expect(plan.getByRole("row", { name: /dest_port/ })).toContainText("443");
  await expect(plan.getByRole("row", { name: /^user/ })).toContainText("Not in the source");
  await expect(section.getByRole("article", { name: "ips" })).toContainText("CIM checks not run for Intrusion_Detection");
  const heartbeat = section.getByRole("article", { name: "heartbeat" });
  await expect(heartbeat).toContainText("No CIM model fits");
  await expect(heartbeat).toContainText("built without CIM mapping");
  await expect(page.getByRole("main")).toContainText("Checked against Splunk 10.6.1: 0 unknown, 1 deprecated");
  expect(dialogs).toEqual([]);
  expect(await page.locator("main script").count()).toBe(0);
});

test("approval report: bundled catalog, skipped key check, and runs before Phase 17c", async ({ page }) => {
  await setup(page);
  await mockCimRun(page, "a41c9e55");
  await page.goto("/runs/a41c9e55?phase=approval");
  await expect(page.getByRole("region", { name: "Data model selection" })).toContainText("Bundled test catalog");
  const validated = page.getByRole("definition").filter({ hasText: "Skipped" });
  await expect(page.locator('dl[aria-label="How it was validated"]')).toContainText("Settings key check");
  await expect(validated).toContainText("Skipped: no spec bundle for Splunk 10.6.1");

  await mockCimRun(page, "0c7731be");
  await page.goto("/runs/0c7731be?phase=approval");
  await expect(page.getByRole("main")).toContainText("Data model selection wasn't recorded for this run");
});

// --- New run sheet ---------------------------------------------------------------------------------

test("new run sheet: XML and TSV, the encodings, and the sandbox's CIM and key check", async ({ page }) => {
  const m = await setup(page);
  Object.assign(m.cims.lab!, { status: "blocked", installed_version: "8.6.0", library: null, library_required: true, fallback: null, splunk_versions: [{ version: "10.4.2", nodes: [], spec_bundle: null }] });
  await page.goto("/runs");
  await page.getByRole("button", { name: "New run" }).click();
  const sheet = page.getByRole("dialog", { name: "New run" });
  const input = sheet.getByLabel("Log file");
  const accept = (await input.getAttribute("accept")) ?? "";
  expect(accept).toContain(".xml");
  expect(accept).toContain(".tsv");
  await expect(input).toHaveAccessibleDescription(/UTF-8, UTF-16 with a byte order mark, or Latin-1/);
  const checks = sheet.getByRole("list", { name: "Checks for this run" });
  await expect(checks).toContainText("CIM checks blocked: upload Splunk_SA_CIM 8.6.0");
  await expect(checks).toContainText("Settings key check: skipped");
  await expect(sheet.getByRole("button", { name: "Start run" })).toBeEnabled();
});

test("library not required: the sheet and the blocked tab name the bundled test catalog, not a parsing-only add-on", async ({ page }) => {
  const m = await setup(page);
  const fallback = { status: "blocked", installed_version: "8.6.0", library: null, library_required: false, fallback: { catalog: "bundled", models: 3 } };
  Object.assign(m.cims.lab!, fallback);
  Object.assign(m.cims["initech-prod"]!, fallback);
  await page.goto("/runs");
  await page.getByRole("button", { name: "New run" }).click();
  const checks = page.getByRole("dialog", { name: "New run" }).getByRole("list", { name: "Checks for this run" });
  await expect(checks).toContainText("CIM: Splunk_SA_CIM 8.6.0 isn't in the library, so this run uses the bundled test catalog (3 data models).");
  await expect(checks).not.toContainText("parsing-only");
  await page.goto("/environments/initech-prod/cim");
  const panel = page.getByRole("region", { name: "CIM", exact: true });
  await expect(panel).toContainText("Until then, runs use the bundled test catalog (3 data models)");
  await expect(panel).not.toContainText("parsing-only");
});

test("upload dialogs stay open while sending, so a refusal is never lost", async ({ page }) => {
  await setup(page);
  let release: () => void = () => {};
  const held = new Promise<void>((ok) => (release = ok));
  await page.route("**/api/engine/cim/library", async (r) => {
    if (r.request().method() !== "POST") return r.fallback();
    await held;
    return r.fulfill({ status: 422, json: { error: { code: "invalid_request", message: "unsafe member path", request_id: "r1", reason: "unsafe_path", member: "../x" }, detail: "unsafe member path" } });
  });
  await page.goto("/environments/cim-library");
  await page.getByRole("button", { name: "Upload Splunk_SA_CIM…", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Upload Splunk_SA_CIM" });
  await dialog.getByLabel("Package file").setInputFiles(file("slow.tgz"));
  await dialog.getByRole("button", { name: "Upload" }).click();
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeDisabled();
  await page.keyboard.press("Escape");
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(dialog).toBeVisible();
  release();
  await expect(dialog.getByRole("alert")).toContainText("points outside the package");
});

test("approval report: the flagged choice is on screen at 1280 x 800 and leads to the section", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await setup(page);
  await mockCimRun(page, "3f9a21c0");
  await page.goto("/runs/3f9a21c0?phase=approval");
  const line = page.getByText("1 data model choice is flagged for you: ips.");
  await expect(line).toBeInViewport();
  await line.getByRole("link", { name: "Check it" }).click();
  await expect(page.locator("#data-model-selection")).toBeFocused();
});
