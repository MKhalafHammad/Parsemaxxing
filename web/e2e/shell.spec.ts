import { expect, LEDGER, mockRun, run, signedInAs, test, user } from "./fixtures";
import { meWithTimes, mockShell, NEEDS, SEARCH } from "./shell-fixtures";

const SECTIONS = ["Overview", "Runs", "Discovery", "Add-ons", "Deployments", "Drift", "Environments", "Knowledge", "Analytics", "Settings"];

for (const role of ["admin", "viewer"] as const) {
  test(`the shell: ten sections, context in the URL, Needs you and the user menu (${role})`, async ({ page }) => {
    await mockShell(page);
    await signedInAs(page, role);
    await page.goto("/");
    const nav = page.getByRole("navigation", { name: "Main" });
    const items = nav.getByRole("listitem");
    await expect(items).toHaveCount(10);
    for (let i = 0; i < SECTIONS.length; i++) await expect(items.nth(i)).toContainText(SECTIONS[i]!);
    await expect(nav.getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
    await expect(nav.getByText("Planned (Phase 18)")).toBeVisible(); // Deployments: listed, not a link
    await expect(nav.getByRole("link", { name: /Deployments/ })).toHaveCount(0);

    // Context: the URL carries it, and navigation keeps it.
    await page.getByLabel("Environment", { exact: true }).selectOption("lab");
    await expect(page).toHaveURL(/\?env=lab$/);
    await expect(page.getByRole("banner")).toContainText("Sandbox");
    await nav.getByRole("link", { name: "Runs" }).click();
    await expect(page).toHaveURL(/\/runs\?env=lab$/);
    await expect(nav.getByRole("link", { name: "Runs" })).toHaveAttribute("aria-current", "page");
    await expect(page.getByLabel("Environment", { exact: true })).toHaveValue("lab");
    await page.getByRole("button", { name: "Show the whole platform" }).click();
    await expect(page).toHaveURL(/\/runs$/);

    // The bell's name has the count; viewers see the same items with "Open" only.
    const bell = page.getByRole("button", { name: "Needs you, 3 items" });
    await bell.click();
    await expect(bell).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByText(role === "admin" ? "Needs you" : "Waiting on an admin", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: role === "admin" ? /^Review profile/ : /^Open\b.*Review the profile/ })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(bell).toHaveAttribute("aria-expanded", "false");
    await expect(bell).toBeFocused();

    // User menu: role word, account links, theme, sign out.
    await page.getByRole("button", { name: /^Account: / }).click();
    await expect(page.getByRole("banner")).toContainText(role === "admin" ? "Admin" : "Viewer");
    for (const name of [/Account security/, /API tokens/, /Help and about/]) await expect(page.getByRole("link", { name })).toBeVisible();
    await expect(page.getByRole("group", { name: "Theme" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign out", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign out everywhere" })).toBeVisible();
  });
}

test("below 1024 px the sidebar is a drawer: Menu opens it, Escape closes it and focus returns", async ({ page }) => {
  await mockShell(page);
  await page.setViewportSize({ width: 1000, height: 800 });
  await page.goto("/runs");
  await expect(page.getByRole("navigation", { name: "Main" })).toBeHidden();
  const menu = page.getByRole("button", { name: "Menu" });
  await menu.click();
  const drawer = page.getByRole("dialog", { name: "Main menu" });
  await expect(drawer.getByRole("navigation", { name: "Main" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(menu).toBeFocused();
});

test("a skip link is the first focusable element", async ({ page }) => {
  await mockShell(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Overview", level: 1 })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
});

test("idle timeout: a warning 2 minutes before, Stay signed in extends it", async ({ page }) => {
  await mockShell(page);
  await meWithTimes(page, 90_000);
  let extended = 0;
  await page.route("**/api/engine/auth/session/extend", (r) => {
    extended++;
    expect(r.request().headers()["x-parsemaxxing"]).toBe("1");
    return r.fulfill({ json: { idle_expires_at: new Date(Date.now() + 30 * 60_000).toISOString(), absolute_expires_at: new Date(Date.now() + 3600_000).toISOString() } });
  });
  await page.goto("/runs");
  const banner = page.getByRole("region", { name: "Session" });
  await expect(banner).toContainText("You will be signed out in 2 minutes because you have been inactive.");
  await page.getByRole("button", { name: "Stay signed in" }).click();
  await expect(banner).toHaveCount(0);
  expect(extended).toBe(1);
});

test("idle timeout: at the end the page goes to sign-in with Your session ended", async ({ page }) => {
  await mockShell(page);
  await page.route("**/api/engine/setup", (r) => r.fulfill({ json: { needed: false } }));
  await meWithTimes(page, 1_500);
  await page.goto("/runs?env=lab");
  await expect(page.getByRole("region", { name: "Session" })).toContainText("signed out in 1 minute");
  await page.route("**/api/engine/auth/me", (r) => r.fulfill({ status: 401, json: { error: { code: "unauthorized", message: "Your session ended.", request_id: "r" }, detail: "x" } }));
  await expect(page).toHaveURL(/\/login\?next=%2Fruns%3Fenv%3Dlab&ended=1$/, { timeout: 10_000 });
});

test("the absolute session end is announced with its time, without Stay signed in", async ({ page }) => {
  await mockShell(page);
  await meWithTimes(page, 30 * 60_000, 60_000);
  await page.goto("/runs");
  await expect(page.getByRole("region", { name: "Session" })).toContainText("Your session ends at");
  await expect(page.getByRole("button", { name: "Stay signed in" })).toHaveCount(0);
});

test("polls are background requests; actions are not", async ({ page }) => {
  await mockShell(page);
  const seen: Record<string, string | undefined> = {};
  page.on("request", (r) => {
    if (!new URL(r.url()).pathname.startsWith("/api/engine/")) return; // not page prefetches (/runs, /environments)
    const p = new URL(r.url()).pathname.replace("/api/engine", "");
    if (["/needs-you", "/auth/me", "/runs", "/settings/ui", "/llm/usage", "/environments"].includes(p)) seen[p] = r.headers()["x-pmx-background"];
  });
  await page.goto("/runs");
  await expect.poll(() => Object.keys(seen).length, { timeout: 10_000 }).toBeGreaterThanOrEqual(3);
  expect(seen["/needs-you"]).toBe("1");
  await expect.poll(() => seen["/llm/usage"]).toBe("1"); // the shell's kill switch read
  await expect.poll(() => seen["/environments"]).toBe("1"); // the context switcher's list
  // The first /auth/me (who is signed in) and the first board load are the person's doing.
  await expect.poll(() => seen["/runs"], { timeout: 8000 }).toBe("1"); // the 3-second refresh
});

test("search: combobox, arrow keys, Enter, empty text, Show all results", async ({ page }) => {
  await mockShell(page);
  await page.goto("/runs");
  await expect(page.getByRole("heading", { name: "Runs", level: 1 })).toBeVisible();
  await page.keyboard.press("Control+k");
  const box = page.getByRole("combobox", { name: "Search runs and add-ons" });
  await expect(box).toBeFocused();
  await page.keyboard.type("acme");
  const list = page.getByRole("listbox", { name: "Search results" });
  await expect(list.getByRole("option")).toHaveCount(3); // a run, an add-on, Show all results
  await expect(list).toContainText("Run e2e00001");
  await expect(list).toContainText("TA-parsemaxxing-acme-vpn");
  await page.keyboard.press("ArrowDown");
  await expect(list.getByRole("option").first()).toHaveAttribute("aria-selected", "true");
  await expect(box).toHaveAttribute("aria-activedescendant", /.+/);
  await page.route("**/api/engine/runs/e2e00001", (r) => r.fulfill({ status: 404, json: { error: { code: "not_found", message: "no such run", request_id: "r" } } }));
  await page.route("**/api/engine/runs/e2e00001/stream", (r) => r.fulfill({ status: 404, body: "" }));
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/runs\/e2e00001$/);

  await page.route("**/api/engine/search*", (r) => r.fulfill({ json: { results: [], truncated: false } }));
  await box.blur();
  await page.keyboard.press("/"); // no single-key shortcuts (WCAG 2.1.4): "/" does nothing
  await expect(box).not.toBeFocused();
  await page.keyboard.press("Control+k");
  await expect(box).toBeFocused();
  await page.keyboard.press("Control+a");
  await page.keyboard.type("fw-02");
  await expect(page.getByRole("listbox", { name: "Search results" })).toContainText('No runs or add-ons match "fw-02".');
  await page.keyboard.press("Escape");
  await expect(page.getByRole("listbox", { name: "Search results" })).toHaveCount(0);

  await page.route("**/api/engine/search*", (r) => r.fulfill({ json: SEARCH }));
  await box.fill("acme");
  await page.getByRole("option", { name: "Show all results" }).click();
  await expect(page).toHaveURL(/\/search\?q=acme$/);
  await expect(page.getByRole("heading", { name: "Search", level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "Runs (1)" })).toContainText("Run e2e00001");

  await page.route("**/api/engine/search*", (r) => r.fulfill({ status: 429, headers: { "Retry-After": "12" }, json: { error: { code: "rate_limited", message: "Too many searches.", request_id: "r" } } }));
  await box.fill("acme2");
  await expect(page.getByRole("listbox", { name: "Search results" })).toContainText("Try again in 12 s.");
});

for (const role of ["admin", "viewer"] as const) {
  test(`Overview: Needs you and the setup checklist (${role})`, async ({ page }) => {
    await mockShell(page, { needs: { items: [...NEEDS.items, { kind: "run_failed", job: "e2e00003", status: "stage_failed", file_name: "acme_dns.log", at: null, actionable: false }], count: 4 } });
    await signedInAs(page, role);
    await page.goto("/");
    const needs = page.getByRole("region", { name: role === "admin" ? "Needs you (4)" : "Waiting on an admin (4)" });
    await expect(needs).toContainText("Review the profile of run e2e00001");
    await expect(needs).toContainText('API token "ci-runner" expires in 2 days');
    await expect(needs).toContainText("Urgent: Run e2e00003: Stage failed");
    await expect(page.getByRole("button", { name: "Needs you, 4 items" })).toBeVisible(); // same count as the bell
    if (role === "admin") {
      await expect(needs.getByRole("link", { name: /^Review and decide/ })).toHaveAttribute("href", "/runs/e2e00002");
      await expect(needs.getByRole("link", { name: /^Open\b.*Run e2e00003/ })).toBeVisible(); // not actionable: Open only
      const list = page.getByRole("list", { name: "Setup checklist" });
      await expect(list).toContainText("Set up the LLM provider · Not done");
      await expect(list).toContainText("Every admin has MFA · Done");
      await expect(list).toContainText("Add a production environment (optional) · Planned (Phase 17)");
      await expect(page.getByRole("link", { name: "Continue setup" }).first()).toHaveAttribute("href", "/setup/continue");
    } else {
      await expect(needs.getByRole("link", { name: /^Review/ })).toHaveCount(0);
      await expect(needs.getByRole("link", { name: /^Open\b/ })).toHaveCount(4);
      await expect(page.getByText("Setup isn't finished. An admin is completing it")).toBeVisible();
      await expect(page.getByRole("list", { name: "Setup checklist" })).toHaveCount(0);
    }
  });
}

test("Overview: a checklist item the engine couldn't check offers Check again", async ({ page }) => {
  const s = { complete: false, items: [{ id: "llm_tested", done: false, blocked: false, optional: false, planned: false, reason: "", unknown: true }] };
  await mockShell(page, { setup: s });
  await page.goto("/");
  await expect(page.getByRole("list", { name: "Setup checklist" })).toContainText("Couldn't check");
  let asked = 0;
  await page.route("**/api/engine/setup/status", (r) => (asked++, r.fulfill({ json: { complete: true, items: [] } })));
  await page.getByRole("button", { name: /Check again/ }).click();
  await expect.poll(() => asked).toBe(1);
});

test("Nothing needs you: the empty state names it", async ({ page }) => {
  await mockShell(page, { needs: { items: [], count: 0 }, setup: { complete: true, items: [] } });
  await page.goto("/");
  await expect(page.getByRole("region", { name: "Needs you (0)" })).toContainText("Nothing needs you.");
  await expect(page.getByText("No runs yet. A run turns sample logs into a tested add-on.")).toBeVisible();
});

test("theme: light, dark or the platform default, as a cookie only; nothing in storage", async ({ page, context }) => {
  await mockShell(page);
  await page.route("**/api/engine/settings/ui", (r) =>
    r.fulfill({ json: { group: "ui", scope: { environment: "", client: "", level: "platform" }, version: 1, fields: { default_theme: { source: "platform", read_only: false, secret: false, set_here: true, settable_here: true, value: "dark" } } } }),
  );
  await page.goto("/runs");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark"); // the platform default
  await page.getByRole("button", { name: /^Account: / }).click();
  await expect(page.getByRole("radio", { name: "Platform default (Dark)" })).toBeChecked();
  await page.getByRole("radio", { name: "Light", exact: true }).check();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  expect((await context.cookies()).find((c) => c.name === "pmx_theme")?.value).toBe("light");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light"); // rendered by the server
  await page.getByRole("button", { name: /^Account: / }).click();
  await page.getByRole("radio", { name: "System", exact: true }).check();
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", /.+/);
  await page.getByRole("radio", { name: "Platform default (Dark)" }).check();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect((await context.cookies()).find((c) => c.name === "pmx_theme")).toBeUndefined();
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
  // The only script-readable cookie is the theme; the session cookie stays HttpOnly.
  await page.getByRole("radio", { name: "Dark", exact: true }).check();
  expect(await page.evaluate(() => document.cookie)).toBe("pmx_theme=dark");
});

test("a page title names the page and client navigation moves focus to its heading", async ({ page }) => {
  await mockShell(page);
  await signedInAs(page, "admin");
  await page.goto("/");
  await expect(page).toHaveTitle("Overview · Parsemaxxing");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "General", level: 1 })).toBeFocused();
  await expect(page).toHaveTitle("General · Parsemaxxing");
});

test("the idle warning stays in view on a long, scrolled page", async ({ page }) => {
  await mockShell(page);
  await mockRun(page, run("awaiting_approval"), LEDGER);
  await meWithTimes(page, 90_000);
  await page.goto("/runs/e2e00001?phase=approval");
  await expect(page.getByRole("heading", { name: "e2e00001", level: 1 })).toBeVisible();
  await page.mouse.wheel(0, 4000);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(500);
  await expect(page.getByRole("button", { name: "Stay signed in" })).toBeInViewport();
});

test("API tokens: the user menu opens them filtered to Mine", async ({ page }) => {
  await mockShell(page);
  const tok = (name: string, owner: string) => ({ id: `00000000-0000-4000-8000-0000000000${name === "ci-runner" ? "aa" : "bb"}`, name, role: "viewer", owner, created_at: "2026-11-19 10:00:00+00:00", expires_at: "2026-12-29 10:00:00+00:00", last_used_at: null, status: "active" });
  await page.route("**/api/engine/auth/tokens", (r) => r.fulfill({ json: [tok("ci-runner", user("admin").username), tok("report-bot", "sam")] }));
  await page.goto("/runs");
  await page.getByRole("button", { name: /^Account: / }).click();
  await page.getByRole("link", { name: /API tokens/ }).click();
  await expect(page).toHaveURL(/\/settings\/api-tokens\?mine=1$/);
  const table = page.getByRole("table", { name: "API tokens" });
  await expect(table).toContainText("ci-runner");
  await expect(table).not.toContainText("report-bot");
  await page.getByLabel("Owner").selectOption("");
  await expect(table).toContainText("report-bot");
});
