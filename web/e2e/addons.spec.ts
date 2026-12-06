import { readFileSync } from "node:fs";

import type { Page } from "@playwright/test";

import { DEPRECATION, DNS, FW, mockAddons, pkgSha, PROXY } from "./addons-fixtures";
import { DIFF_MARKERS, expect, LEDGER, MASKED, mockRun, run, signedInAs, test, XSS } from "./fixtures";
import { mockShell } from "./shell-fixtures";

// Phase 17b add-on screens (docs/ux/screens-addons.md acceptance). Engine mocked, synthetic data.

async function setup(page: Page, role: "admin" | "viewer" = "admin", opts: Parameters<typeof mockAddons>[1] = {}) {
  await mockShell(page);
  const calls = await mockAddons(page, opts);
  await signedInAs(page, role);
  const dialogs: string[] = [];
  page.on("dialog", (d) => (dialogs.push(d.message()), void d.dismiss()));
  return { calls, dialogs };
}

test("/tas redirects permanently to /addons, keeping the query", async ({ request }) => {
  for (const [from, to] of [["/tas", "/addons"], ["/tas?q=fw", "/addons?q=fw"]]) {
    const r = await request.get(from!, { maxRedirects: 0 });
    expect(r.status(), from).toBe(308);
    expect(new URL(r.headers()["location"]!, "http://x").pathname + new URL(r.headers()["location"]!, "http://x").search).toBe(to);
  }
});

for (const role of ["admin", "viewer"] as const) {
  test(`add-ons list: rows, filter in the URL, migration notice for admins only (${role})`, async ({ page }) => {
    const { calls } = await setup(page, role);
    await page.goto("/addons");
    await expect(page.getByRole("heading", { name: "Add-ons", level: 1 })).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Add-ons" })).toHaveAttribute("aria-current", "page");
    await expect(page.getByText("Not filtered by customer")).toBeVisible();
    const rows = page.getByRole("table", { name: "Add-ons" }).locator("tbody tr");
    await expect(rows).toHaveCount(3);
    const fw = rows.filter({ hasText: FW });
    await expect(fw.locator("td").nth(2)).toHaveText("1.2.0");
    await expect(fw.locator("td").nth(3)).toHaveText("1.4.0 · lab runs an older version");
    await expect(fw).toContainText("5 versions");
    await expect(rows.filter({ hasText: DNS })).toContainText("Legacy name");
    await expect(rows.filter({ hasText: DNS })).toContainText("Integrity failed");

    const panel = page.getByRole("status").filter({ hasText: "aren't in the package store" }).or(page.getByRole("status").filter({ hasText: "isn't in the package store" }));
    if (role === "admin") {
      await expect(panel).toContainText("1 version from v1 isn't in the package store.");
      await panel.getByText("Show versions").click();
      await expect(panel.getByRole("listitem")).toHaveText(`${DNS} 1.0.0 · Package missing`);
      await expect(panel.getByRole("link")).toHaveAttribute("href", `/addons/${DNS}/versions/1.0.0`);
    } else {
      await expect(page.getByText("in the package store")).toHaveCount(0);
      expect(calls.some((c) => c.path === "/addons/migration")).toBe(false);
    }

    await page.getByLabel("Filter by add-on or sourcetype").fill("proxy");
    await expect(rows).toHaveCount(1);
    await expect(page).toHaveURL(/\/addons\?q=proxy$/);
    await page.reload();
    await expect(page.getByLabel("Filter by add-on or sourcetype")).toHaveValue("proxy");
    await expect(rows).toHaveCount(1);
    await page.getByLabel("Filter by add-on or sourcetype").fill("nothing-matches");
    await page.getByRole("button", { name: "Clear filters" }).click();
    await expect(rows).toHaveCount(3);
  });

  test(`add-ons list empty: the next action for admins only (${role})`, async ({ page }) => {
    await setup(page, role, { empty: true });
    await page.goto("/addons");
    if (role === "admin") {
      await expect(page.getByText("No add-ons yet. An add-on appears here when you approve a run.")).toBeVisible();
      await expect(page.getByRole("main").getByRole("link", { name: "New run" })).toBeVisible();
    } else {
      await expect(page.getByText("No add-ons yet.", { exact: true })).toBeVisible();
      await expect(page.getByRole("main").getByRole("link", { name: "New run" })).toHaveCount(0);
    }
  });
}

test("add-on page: where it runs, timeline order and badges, compare in three steps", async ({ page }) => {
  await setup(page);
  await page.goto(`/addons/${FW}`);
  await expect(page.getByRole("heading", { name: FW, level: 1 })).toBeVisible();
  await expect(page).toHaveTitle(`${FW} · Add-ons · Parsemaxxing`);
  const where = page.getByRole("table", { name: `Where ${FW} runs` });
  await expect(where.locator("tbody tr")).toHaveCount(1);
  await expect(where.locator("tbody tr")).toContainText("lab");
  await expect(where.locator("tbody td").nth(1)).toHaveText("1.2.0");
  await expect(where).toContainText("reverted by Avery");
  await expect(where).toContainText("Newer version available: 1.4.0");
  await expect(page.getByText("Production environments appear here when deployments arrive (Phase 18).")).toBeVisible();

  const timeline = page.getByRole("list", { name: `Versions of ${FW}, newest first` });
  const items = timeline.locator(":scope > li");
  const texts = await items.allInnerTexts();
  const order = texts.map((t) => (t.includes("lab reverted to 1.2.0 by Avery") ? "revert" : t.includes(" deprecated by ") ? "event" : (/^(\d+\.\d+\.\d+)/.exec(t)?.[1] ?? "event")));
  expect(order.filter((x) => x !== "event")).toEqual(["revert", "1.4.0", "1.3.0", "1.2.0", "1.1.0", "1.0.0"]);
  await expect(items.filter({ hasText: /^1\.1\.0(?! deprecated)/ })).toContainText("Deprecated");
  await expect(items.filter({ hasText: /^1\.4\.0/ })).toContainText("Latest");
  await expect(items.filter({ hasText: /^1\.4\.0/ })).toContainText("No regression set");
  await expect(items.filter({ hasText: /^1\.4\.0/ })).toContainText("Approved by Avery");
  await expect(items.filter({ hasText: /^1\.4\.0/ })).toContainText("patches 1.3.0");
  await expect(items.filter({ hasText: /^1\.0\.0/ })).toContainText("first version");
  await expect(items.filter({ hasText: /^1\.2\.0/ })).toContainText("Runs on lab");
  await expect(timeline).toContainText(`1.1.0 deprecated by Avery: ${DEPRECATION}`);
  await expect(timeline).not.toContainText("downloaded");

  // Compare versions, then From = 1.2.0: the 1.2.0 to 1.4.0 compare.
  await page.getByRole("link", { name: "Compare versions" }).click();
  await expect(page).toHaveURL(/\/compare/);
  await page.getByLabel("From", { exact: true }).selectOption("1.2.0");
  await expect(page).toHaveURL(/from=1\.2\.0&to=1\.4\.0/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(`Compare ${FW} 1.2.0 and 1.4.0`);
});

test("lineage tree: a branch after a revert, arrow keys, Enter opens the version", async ({ page }) => {
  await setup(page);
  await page.goto(`/addons/${PROXY}?view=lineage`);
  await expect(page.getByRole("button", { name: "Lineage tree" })).toHaveAttribute("aria-pressed", "true");
  const tree = page.getByRole("tree", { name: `Lineage of ${PROXY}` });
  const root = tree.getByRole("treeitem", { name: /^1\.0\.0/ });
  await expect(root).toHaveAttribute("aria-level", "1");
  const children = tree.locator('[role=treeitem][aria-level="2"]');
  await expect(children).toHaveCount(2);
  await expect(children.nth(0)).toHaveAccessibleName("1.1.0");
  await expect(children.nth(1)).toHaveAccessibleName("1.2.0, Runs on lab, Latest");
  await expect(page.getByText("A branch means an update was made from an older version")).toBeVisible();
  await root.focus();
  await page.keyboard.press("ArrowDown");
  await expect(tree.getByRole("treeitem", { name: "1.1.0" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(`/addons/${PROXY}/versions/1.2.0`);
});

test("viewer: the lab action on the add-on page is Admin only and sends nothing", async ({ page }) => {
  const { calls } = await setup(page, "viewer");
  await page.goto(`/addons/${FW}`);
  const roll = page.getByRole("button", { name: "Roll lab forward to 1.4.0…" });
  await expect(roll).toHaveAttribute("aria-disabled", "true");
  await expect(roll).toHaveAccessibleDescription("Admin only");
  await roll.click({ force: true });
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  expect(calls.filter((c) => c.method === "POST")).toEqual([]);
});

test("unknown add-on and unknown version: not found with a way back", async ({ page }) => {
  const { calls } = await setup(page);
  await page.goto("/addons/TA-parsemaxxing-acme-xx");
  await expect(page.getByRole("heading", { name: "Add-on not found", level: 1 })).toBeVisible();
  await expect(page.getByText("No add-on named TA-parsemaxxing-acme-xx is registered.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Open Add-ons" })).toHaveAttribute("href", "/addons");
  // A name outside the engine's pattern is not even asked for.
  const before = calls.length;
  await page.goto("/addons/%3Cscript%3Ex%3C%2Fscript%3E");
  await expect(page.getByRole("heading", { name: "Add-on not found", level: 1 })).toBeVisible();
  await expect(page.getByText("No add-on named <script>x</script> is registered.")).toBeVisible();
  expect(calls.slice(before).filter((c) => c.path.includes("script"))).toEqual([]);
  await page.goto(`/addons/${FW}/versions/9.9.9`);
  await expect(page.getByRole("heading", { name: "Version not found", level: 1 })).toBeVisible();
  await expect(page.getByText(`${FW} has no version 9.9.9.`)).toBeVisible();
});

test("version page: ?file= deep link opens the conf pane on the Files tab", async ({ page }) => {
  await setup(page);
  await page.goto(`/addons/${FW}/versions/1.3.0?file=default/props.conf`);
  await expect(page.getByRole("heading", { name: `${FW} 1.3.0`, level: 1 })).toBeVisible();
  await expect(page).toHaveTitle(`${FW} 1.3.0 · Add-ons · Parsemaxxing`);
  await expect(page.getByRole("tab", { name: "Files" })).toHaveAttribute("aria-selected", "true");
  const tree = page.getByRole("tree", { name: `Files in ${FW} 1.3.0` });
  await expect(tree.getByRole("treeitem", { name: /^default\/props\.conf, / })).toHaveAttribute("aria-selected", "true");
  const pane = page.getByRole("region", { name: /^default\/props\.conf, \d+ lines$/ });
  await expect(pane).toContainText("TIME_FORMAT");
  await expect(pane.getByRole("button", { name: "Explain settings" })).toHaveAttribute("aria-pressed", "false");
  // Selecting another file replaces ?file= (Back leaves the page).
  await tree.getByRole("treeitem", { name: /^default\/app\.conf, / }).click();
  await expect(page).toHaveURL(/file=default%2Fapp\.conf/);
  await expect(page.getByRole("region", { name: /^default\/app\.conf, / })).toContainText("version");
});

test("version page: file contents stay text (README markup is shown, never run)", async ({ page }) => {
  const { dialogs } = await setup(page);
  await page.goto(`/addons/${FW}/versions/1.2.0?file=README.txt`);
  const pane = page.getByRole("region", { name: /^README\.txt, / });
  await expect(pane).toContainText("<script>alert(1)</script>");
  await expect(pane).toContainText("<img src=x onerror=alert(2)>");
  await expect(pane.locator("script, img")).toHaveCount(0);
  expect(dialogs).toEqual([]);
  // The CSV lookup is a table with a header row.
  await page.goto(`/addons/${FW}/versions/1.4.0?file=lookups/acme_fw_actions.csv`);
  await expect(page.getByRole("table", { name: "acme_fw_actions.csv, 2 rows" })).toBeVisible();
  await page.getByRole("button", { name: "Show as text" }).click();
  await expect(page.getByRole("region", { name: /^lookups\/acme_fw_actions\.csv/ })).toContainText("action,action_name");
});

test("version page: a path not in the file list sends no file request", async ({ page }) => {
  const { calls } = await setup(page);
  for (const bad of ["../../etc/passwd", "/etc/passwd", "%2e%2e%2fapp.conf", "default/missing.conf"]) {
    await page.goto(`/addons/${FW}/versions/1.3.0?file=${bad}`);
    await expect(page.getByText(`isn't a file in ${FW} 1.3.0. Pick a file from the list.`), bad).toBeVisible();
    await expect(page.getByRole("tree", { name: `Files in ${FW} 1.3.0` })).toBeVisible();
  }
  expect(calls.filter((c) => c.path.includes("/files/"))).toEqual([]);
});

test("version page: a viewer downloads the package and SHA256SUMS; the full hash shows first", async ({ page }) => {
  const { calls } = await setup(page, "viewer");
  await page.goto(`/addons/${FW}/versions/1.3.0`);
  await expect(page.getByRole("main").getByText(pkgSha(FW, "1.3.0"), { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: `Copy SHA-256 of ${FW} 1.3.0 package` })).toBeVisible();
  const [pkg] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download package" }).click()]);
  expect(pkg.suggestedFilename()).toBe(`${FW}-1.3.0.tgz`);
  await expect(page.getByRole("status").filter({ hasText: `Downloading ${FW}-1.3.0.tgz` })).toBeVisible();
  await page.getByRole("button", { name: "More" }).click();
  const [sums] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download SHA256SUMS" }).click()]);
  expect(sums.suggestedFilename()).toBe("SHA256SUMS");
  expect(readFileSync((await sums.path())!, "utf8").split("\n")[0]).toMatch(new RegExp(`${FW}-1\\.3\\.0\\.tgz$`));
  expect(calls.some((c) => c.path.endsWith("/1.3.0/download"))).toBe(true);
});

test("version page: the lab action follows what lab runs", async ({ page }) => {
  await setup(page);
  await page.goto(`/addons/${FW}/versions/1.4.0`);
  await expect(page.getByRole("button", { name: "Roll lab forward to this version…" })).toBeVisible();
  await page.goto(`/addons/${FW}/versions/1.1.0`);
  await expect(page.getByRole("button", { name: "Revert lab to this version…" })).toBeVisible();
  await page.goto(`/addons/${FW}/versions/1.2.0`);
  await expect(page.getByText("Runs on lab now")).toBeVisible();
  await expect(page.getByRole("button", { name: /lab to this version/ })).toHaveCount(0);
  await page.goto(`/addons/${FW}/versions/1.4.0`);
  await expect(page.getByRole("tabpanel")).toContainText("Not stored: secret found. Updates will need fresh samples.");
});

test("a downloaded package whose bytes don't match the recorded SHA-256 is not saved", async ({ page }) => {
  await setup(page, "viewer", { tamper: true });
  let saved = 0;
  page.on("download", () => saved++);
  await page.goto(`/addons/${FW}/versions/1.3.0`);
  await page.getByRole("button", { name: "Download package" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "The stored package for 1.3.0 failed its hash check." })).toBeVisible();
  await page.goto(`/addons/${FW}/versions/1.2.0`);
  await page.getByRole("button", { name: "More" }).click();
  await page.getByRole("button", { name: "Download tested package" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "The stored package for 1.2.0 failed its hash check." })).toBeVisible();
  expect(saved).toBe(0);
});

test("a malformed % in the address shows not found instead of breaking", async ({ page }) => {
  await setup(page);
  for (const path of ["/addons/TA-parsemaxxing-acme%E0%A4%A", "/addons/TA-parsemaxxing-acme%E0%A4%A/compare", `/addons/${FW}/versions/%E0%A4%A`]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: /not found$/, level: 1 }), path).toBeVisible();
  }
});

test("revert lab to a deprecated version: typed confirmation, newer versions kept and still downloadable", async ({ page }) => {
  const { calls } = await setup(page);
  await page.goto(`/addons/${FW}/versions/1.1.0`);
  await expect(page.getByRole("status").filter({ hasText: "1.1.0 is deprecated." })).toContainText(DEPRECATION);
  await page.getByRole("button", { name: "Revert lab to this version…" }).click();
  const dlg = page.getByRole("alertdialog", { name: `Revert lab to ${FW} 1.1.0?` });
  await expect(dlg).toContainText("Newer versions are kept.");
  await expect(dlg).toContainText("1.2.0, 1.3.0 and 1.4.0");
  await expect(dlg).not.toContainText("Production environments appear here");
  await expect(dlg).toContainText("Sandbox");
  await expect(dlg).toContainText("lab");
  await expect(dlg).toContainText(pkgSha(FW, "1.1.0"));
  await expect(dlg.getByRole("button", { name: "Cancel" })).toBeFocused();
  const go = dlg.getByRole("button", { name: "Revert lab to 1.1.0" });
  await expect(go).toHaveAttribute("aria-disabled", "true");
  await expect(go).toHaveClass(/opacity-50/);
  await expect(go).toHaveAccessibleDescription(/Type 1\.1\.0 to confirm/);
  await go.click({ force: true });
  await expect(dlg.getByLabel("Type 1.1.0 to confirm")).toBeFocused();
  expect(calls.filter((c) => c.path.endsWith("/revert"))).toEqual([]);
  await dlg.getByLabel("Type 1.1.0 to confirm").fill("1.1.0");
  await expect(go).not.toHaveAttribute("aria-disabled", "true");
  await go.click();
  await expect(dlg).toBeHidden();
  expect(calls.filter((c) => c.path.endsWith("/revert")).map((c) => c.body)).toEqual([{ environment: "lab", confirm: "1.1.0" }]);
  await expect(page.getByRole("status").filter({ hasText: `lab runs ${FW} 1.1.0. Newer versions are kept.` })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  await expect(page.getByText("Runs on lab now")).toBeVisible();

  await page.goto(`/addons/${FW}`);
  await expect(page.getByRole("table", { name: `Where ${FW} runs` }).locator("tbody td").nth(1)).toHaveText("1.1.0");
  const [d] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download 1.4.0" }).click()]);
  expect(d.suggestedFilename()).toBe(`${FW}-1.4.0.tgz`);
});

test("a 409 integrity failure on revert: lab was not changed, then the integrity-failed banner", async ({ page }) => {
  await setup(page, "admin", { integrityOnRevert: true });
  await page.goto(`/addons/${FW}/versions/1.0.0`);
  await page.getByRole("button", { name: "Revert lab to this version…" }).click();
  const dlg = page.getByRole("alertdialog");
  await dlg.getByRole("button", { name: "Revert lab to 1.0.0" }).click();
  await expect(dlg.getByRole("alert")).toContainText("lab was not changed.");
  await expect(dlg.getByRole("alert")).toContainText("The stored package for 1.0.0 failed its hash check.");
  await dlg.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "The stored package for 1.0.0 failed its hash check." })).toBeVisible();
  await expect(page.getByRole("button", { name: "Download package" })).toHaveAttribute("aria-disabled", "true");
});

test("a 409 package missing on revert names the version and switches the page to the missing state", async ({ page }) => {
  await setup(page, "admin", { missingOnRevert: true });
  await page.goto(`/addons/${FW}/versions/1.0.0`);
  await page.getByRole("button", { name: "Revert lab to this version…" }).click();
  const dlg = page.getByRole("alertdialog");
  await dlg.getByRole("button", { name: "Revert lab to 1.0.0" }).click();
  await expect(dlg.getByRole("alert")).toContainText("lab was not changed.");
  await expect(dlg.getByRole("alert")).toContainText("The package for 1.0.0 isn't in the package store.");
  await expect(dlg.getByRole("alert")).toContainText("Pick another version, or restore it (see the banner).");
  await dlg.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "The package for 1.0.0 isn't in the package store." })).toBeVisible();
});

test("integrity failed and package missing versions: banners, disabled actions, recorded hash kept", async ({ page }) => {
  await setup(page);
  await page.goto(`/addons/${DNS}/versions/1.0.1`);
  await expect(page.getByRole("alert").filter({ hasText: "The stored package for 1.0.1 failed its hash check." })).toBeVisible();
  await expect(page.getByRole("link", { name: "Open Security health" })).toBeVisible();
  for (const name of ["Download package", "Compare with…"]) {
    const el = page.getByRole("main").getByRole(name === "Download package" ? "button" : "link", { name });
    await expect(el, name).toHaveAttribute("aria-disabled", "true");
    await expect(el, name).toHaveAccessibleDescription("Integrity failed");
  }
  await expect(page.getByRole("tab", { name: /Files/ })).toHaveAttribute("aria-disabled", "true");
  await expect(page.getByText("Runs on lab now")).toBeVisible(); // lab runs 1.0.1: no lab button
  await expect(page.getByRole("main").getByText(pkgSha(DNS, "1.0.1"), { exact: true })).toBeVisible();
  await expect(page.getByText("This add-on keeps its v1 name")).toBeVisible();
  await expect(page.getByText("Registered in v1 (approver not recorded)").first()).toBeVisible();

  await page.goto(`/addons/${DNS}/versions/1.0.0`);
  await expect(page.getByRole("alert").filter({ hasText: "The package for 1.0.0 isn't in the package store." })).toContainText("parsemaxxing addons migrate-store");
  await expect(page.getByRole("button", { name: "Revert lab to this version…" })).toHaveAttribute("aria-disabled", "true");
  await signedInAs(page, "viewer");
  await page.reload();
  await expect(page.getByRole("alert").filter({ hasText: "isn't in the package store" })).toContainText("Ask an admin to restore it.");
});

test("viewer on a version: lab action and Deprecate are Admin only; Compare with installed is planned for all", async ({ page }) => {
  const { calls } = await setup(page, "viewer");
  await page.goto(`/addons/${FW}/versions/1.4.0`);
  const lab = page.getByRole("button", { name: "Roll lab forward to this version…" });
  await expect(lab).toHaveAttribute("aria-disabled", "true");
  await expect(lab).toHaveAccessibleDescription("Admin only");
  await page.getByRole("button", { name: "More" }).click();
  const dep = page.getByRole("button", { name: "Deprecate…" });
  await expect(dep).toHaveAttribute("aria-disabled", "true");
  await expect(dep).toHaveAccessibleDescription("Admin only");
  await dep.click({ force: true });
  const installed = page.getByRole("button", { name: "Compare with installed…" });
  await expect(installed).toHaveAttribute("aria-disabled", "true");
  await expect(installed).toHaveAccessibleDescription("Planned (Phase 18)");
  expect(calls.filter((c) => c.method === "POST")).toEqual([]);
  await expect(page.getByRole("link", { name: "Open Security health" })).toHaveCount(0);
});

test("deprecate and remove the deprecation, with a reason", async ({ page }) => {
  const { calls } = await setup(page);
  await page.goto(`/addons/${FW}/versions/1.3.0`);
  await page.getByRole("button", { name: "More" }).click();
  await page.getByRole("button", { name: "Deprecate…" }).click();
  const dlg = page.getByRole("alertdialog", { name: `Deprecate ${FW} 1.3.0?` });
  await expect(dlg.getByRole("button", { name: "Cancel" })).toBeFocused();
  await expect(dlg.getByRole("button", { name: "Deprecate 1.3.0" })).toBeDisabled();
  await dlg.getByLabel("Reason (required)").fill("Test");
  await dlg.getByRole("button", { name: "Deprecate 1.3.0" }).click();
  await expect(page.getByRole("status").filter({ hasText: "1.3.0 is deprecated." }).first()).toBeVisible();
  expect(calls.filter((c) => c.method === "POST")).toEqual([{ method: "POST", path: `/addons/${FW}/versions/1.3.0/deprecate`, body: { reason: "Test" } }]);
  await expect(page.getByRole("status").filter({ hasText: "1.3.0 is deprecated. Test" })).toBeVisible();
  await expect(page.getByRole("main").getByText("Deprecated", { exact: true }).first()).toBeVisible();

  await page.getByRole("button", { name: "More" }).click();
  await page.getByRole("button", { name: "Remove deprecation…" }).click();
  const undo = page.getByRole("alertdialog", { name: `Remove the deprecation of ${FW} 1.3.0?` });
  await undo.getByLabel("Reason (required)").fill("Fixed upstream");
  await undo.getByRole("button", { name: "Remove deprecation" }).click();
  await expect(page.getByRole("status").filter({ hasText: "1.3.0 is no longer deprecated." })).toBeVisible();
  expect(calls.filter((c) => c.method === "POST").at(-1)).toEqual({ method: "POST", path: `/addons/${FW}/versions/1.3.0/undeprecate`, body: { reason: "Fixed upstream" } });
});

test("compare: deep link, settings table, side by side without markers, swap, revert note", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await setup(page);
  await page.goto(`/addons/${FW}/compare?from=1.2.0&to=1.4.0&file=default/props.conf`);
  await expect(page.getByRole("heading", { name: `Compare ${FW} 1.2.0 and 1.4.0`, level: 1 })).toBeVisible();
  const main = page.getByRole("main");
  await expect(main).toContainText("From 1.2.0 to 1.4.0: 2 files changed, 1 added, 0 removed.");
  await expect(main).toContainText("lab was reverted from 1.4.0 to 1.2.0 on 2026-11-30.");
  const list = page.getByRole("list", { name: "Files compared" });
  await expect(list.getByRole("button", { name: /default\/props\.conf/ })).toHaveAttribute("aria-current", "true");
  await expect(list.getByRole("button", { name: /lookups\/acme_fw_actions\.csv/ })).toContainText("Added");
  const settings = page.getByRole("table", { name: "Settings changed in default/props.conf" });
  const stanzas = new Set(await settings.locator("tbody tr td:first-child").allInnerTexts());
  expect([...stanzas].sort()).toEqual(["acme:fw", "source::acme_fw"]);
  const sxs = page.getByRole("region", { name: "default/props.conf, 1.2.0 and 1.4.0 side by side" });
  await expect(sxs).toBeVisible();
  for (const cell of await sxs.locator("td").allInnerTexts()) expect(cell).not.toMatch(/^[+-]/);
  expect(await main.innerText()).not.toMatch(DIFF_MARKERS);
  await expect(sxs.locator("tr[data-op=add]").first()).toContainText("Added");

  await page.getByRole("button", { name: "Swap from and to" }).click();
  await expect(page).toHaveURL(/from=1\.4\.0&to=1\.2\.0&file=default%2Fprops\.conf/);
  await expect(main).toContainText("Showing changes from the newer version 1.4.0 back to the older 1.2.0.");
  await expect(page.getByRole("list", { name: "Files compared" }).getByRole("button", { name: /lookups\/acme_fw_actions\.csv/ })).toContainText("Removed");
  await expect(page.getByRole("region", { name: "default/props.conf, 1.4.0 and 1.2.0 side by side" }).locator("tr[data-op=remove]").first()).toContainText("Removed");

  await page.getByRole("button", { name: "Copy link" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Link copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(page.url());
});

test("compare: the same version twice sends no request; unknown versions and files are named", async ({ page }) => {
  const { calls } = await setup(page);
  await page.goto(`/addons/${FW}/compare?from=1.3.0&to=1.3.0`);
  await expect(page.getByText("Pick two different versions.")).toBeVisible();
  await page.goto(`/addons/${FW}/compare?from=9.9.9&to=1.3.0`);
  await expect(page.getByText(`${FW} has no version 9.9.9. Pick a version.`)).toBeVisible();
  await expect(page.getByLabel("From", { exact: true })).toHaveValue("");
  expect(calls.filter((c) => c.path.endsWith("/compare"))).toEqual([]);
  await page.goto(`/addons/${FW}/compare?from=1.0.0&to=1.1.0`);
  await expect(page.getByRole("main")).toContainText("From 1.0.0 to 1.1.0:");
  await expect(page.getByRole("main")).not.toContainText("lab was reverted");
  await page.goto(`/addons/${FW}/compare?from=1.2.0&to=1.3.0&file=default/missing.conf`);
  await expect(page.getByText("default/missing.conf isn't in either version.")).toBeVisible();
  await expect(page.getByRole("list", { name: "Files compared" })).toBeVisible();
});

test("approval report: the approver sees the masked regression set that will be kept", async ({ page }) => {
  const { dialogs } = await setup(page, "viewer");
  await mockRun(page, run("awaiting_approval"), LEDGER);
  await page.goto("/runs/e2e00001?phase=approval");
  const section = page.getByRole("region", { name: "Masked regression set" }).or(page.locator("section[aria-labelledby=masked]"));
  await expect(section).toContainText("Approving also keeps this masked sample set with the version for future update tests. Check that no real names, hosts or secrets remain.");
  await expect(section).toContainText(MASKED.sha256);
  const lines = page.getByRole("region", { name: "Masked sample lines, 2 of 300" });
  await expect(lines).toContainText("user1@example.com");
  await expect(lines).toContainText(XSS);
  await expect(lines.locator("script, img")).toHaveCount(0);
  await expect(section).toContainText("Showing the first 2 of 300 lines.");
  expect(dialogs).toEqual([]);

  await page.route("**/api/engine/runs/e2e00001/masked-regression", (r) => r.fulfill({ json: { status: "not_stored", reason: "secret found" } }));
  await page.reload();
  await expect(page.locator("section[aria-labelledby=masked]")).toContainText("No masked sample set will be kept: secret found. Updates will need fresh samples.");
});

test("approve sends masked_sha256 only for a masked set the approver was shown", async ({ page }) => {
  await setup(page);
  await mockRun(page, run("awaiting_approval"), LEDGER);
  const bodies: Record<string, unknown>[] = [];
  await page.route("**/api/engine/runs/e2e00001/approve", (r) => (bodies.push(JSON.parse(r.request().postData() || "{}")), r.fulfill({ json: { status: "approved" } })));
  const approve = async () => {
    await page.getByRole("button", { name: "Approve…" }).click();
    await page.getByRole("button", { name: "Yes, approve" }).click();
    await expect.poll(() => bodies.length).toBeGreaterThan(0);
  };

  await page.goto("/runs/e2e00001?phase=approval");
  await expect(page.getByRole("region", { name: "Masked sample lines, 2 of 300" })).toBeVisible();
  await approve();
  expect(bodies.pop()).toEqual({ sha256: "a".repeat(64), masked_sha256: MASKED.sha256 });

  // Approving from another phase, where the set was never shown: no masked_sha256.
  await page.goto("/runs/e2e00001?phase=extraction&attempt=2");
  await approve();
  expect(bodies.pop()).toEqual({ sha256: "a".repeat(64) });

  // The set failed to load: approve stays enabled, says so, and keeps nothing.
  await page.route("**/api/engine/runs/e2e00001/masked-regression", (r) => r.fulfill({ status: 500, json: { detail: "boom" } }));
  await page.goto("/runs/e2e00001?phase=approval");
  await expect(page.locator("section[aria-labelledby=masked]")).toContainText("The masked sample set couldn't be loaded, so it won't be kept with this version.");
  await page.getByRole("button", { name: "Approve…" }).click();
  await expect(page.getByRole("alertdialog")).toContainText("The masked sample set couldn't be loaded, so it won't be kept with this version.");
  await page.getByRole("button", { name: "Yes, approve" }).click();
  await expect.poll(() => bodies.length).toBe(1);
  expect(bodies.pop()).toEqual({ sha256: "a".repeat(64) });
});
