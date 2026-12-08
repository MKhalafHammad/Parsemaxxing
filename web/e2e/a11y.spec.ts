import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

import type { Page } from "@playwright/test";

import { expect, LEDGER, ldapView, mockRun, run, signedInAs, test, user } from "./fixtures";
import { CIM_DETAILS, CIM_ENVS, mockCim, mockCimRun } from "./cim-fixtures";
import { mockEnvironments, mockShell } from "./shell-fixtures";

// axe-core is already in the tree (through eslint-plugin-jsx-a11y); no new dependency. It is
// evaluated through the DevTools protocol, which the page's CSP does not apply to.
const AXE = readFileSync(createRequire(__filename).resolve("axe-core/axe.min.js"), "utf8");

type Violation = { id: string; impact: string | null; nodes: { target: string[] }[] };
async function serious(page: Page): Promise<string[]> {
  await page.evaluate(AXE);
  const found = await page.evaluate(async () => {
    const axe = (window as unknown as { axe: { run: (c: Document, o: object) => Promise<{ violations: Violation[] }> } }).axe;
    const r = await axe.run(document, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] } });
    return r.violations;
  });
  return found.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

async function mockAccount(page: Page) {
  await page.route("**/api/engine/setup", (r) => r.fulfill({ json: { needed: false } }));
  await page.route("**/api/engine/auth/sessions", (r) =>
    r.fulfill({ json: [{ id: "00000000-0000-4000-8000-0000000000s1", created_at: "2026-11-19 09:00:00+00:00", last_seen_at: "2026-11-19 10:00:00+00:00", expires_at: "2026-11-19 21:00:00+00:00", ip: "192.0.2.10", user_agent: "Firefox on Linux", current: true }] }),
  );
  await page.route("**/api/engine/auth/users", (r) => r.fulfill({ json: [user("admin"), user("viewer")] }));
  await page.route("**/api/engine/auth/tokens", (r) =>
    r.fulfill({ json: [{ id: "00000000-0000-4000-8000-0000000000aa", name: "ci-runner", role: "viewer", owner: "avery", created_at: "2026-11-19 10:00:00+00:00", expires_at: "2026-11-29 10:00:00+00:00", last_used_at: null, status: "active" }] }),
  );
  await page.route("**/api/engine/audit*", (r) =>
    r.fulfill({ json: [{ id: 1, at: "2026-11-19 10:00:00+00:00", actor: "avery", user_id: null, event: "login", outcome: "success", ip: "192.0.2.10", detail: {} }] }),
  );
  await page.route("**/api/engine/auth/mfa/enrol", (r) => r.fulfill({ json: { secret: "JBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/Parsemaxxing:avery?secret=JBSWY3DPEHPK3PXP" } }));
  await page.route("**/api/engine/auth/ldap", (r) => r.fulfill({ json: ldapView({ missing_for_enable: ["ca_bundle"] }) }));
  await page.route("**/api/engine/runs", (r) => r.fulfill({ json: [] }));
  await page.route("**/api/engine/tas", (r) => r.fulfill({ json: [] }));
}

const PAGES: [string, string][] = [
  ["/login", "Sign in"],
  ["/login/mfa", "Enter your MFA code"],
  ["/login/recovery", "Use a recovery code"],
  ["/setup", "Setup is already complete"],
  ["/mfa/enrol", "Set up MFA"],
  ["/me/security", "Account security"],
  ["/settings/api-tokens", "API tokens"],
  ["/settings/users", "Users"],
  ["/settings/audit-log", "Audit log"],
  ["/settings/authentication", "Authentication and LDAP"],
  ["/runs", "Runs"],
];

for (const role of ["admin", "viewer"] as const) {
  test(`no serious or critical axe violations on the auth and account pages (${role})`, async ({ page }) => {
    await mockAccount(page);
    await signedInAs(page, role);
    for (const [path, heading] of PAGES) {
      await page.goto(path);
      await expect(page.getByRole("heading", { name: heading, level: 1 }), path).toBeVisible();
      expect(await serious(page), path).toEqual([]);
    }
    // The setup form itself (no admin yet), and the forced enrolment with its setup key.
    await page.route("**/api/engine/setup", (r) => r.fulfill({ json: { needed: true } }));
    await page.goto("/setup");
    await expect(page.getByRole("heading", { name: "Create the first admin", level: 1 })).toBeVisible();
    expect(await serious(page), "/setup form").toEqual([]);
    await signedInAs(page, role, "enrol");
    await page.goto("/mfa/enrol");
    await expect(page.getByLabel("Setup key")).toBeVisible();
    expect(await serious(page), "/mfa/enrol forced").toEqual([]);
  });
}

// Every screen inside the shell, as admin and viewer, in the light and the dark theme.
const SHELL_PAGES: [string, string][] = [
  ["/", "Overview"],
  ["/runs", "Runs"],
  ["/runs/e2e00001", "e2e00001"],
  ["/runs/e2e00001?phase=extraction&attempt=2", "e2e00001"],
  ["/runs/e2e00001?phase=approval", "e2e00001"],
  ["/addons", "Add-ons"],
  ["/addons/TA-parsemaxxing-acme-fw", "TA-parsemaxxing-acme-fw"],
  ["/addons/TA-parsemaxxing-acme-proxy?view=lineage", "TA-parsemaxxing-acme-proxy"],
  ["/addons/TA-parsemaxxing-acme-fw/versions/1.2.0", "TA-parsemaxxing-acme-fw 1.2.0"],
  ["/addons/TA-parsemaxxing-acme-fw/versions/1.4.0?file=lookups/acme_fw_actions.csv", "TA-parsemaxxing-acme-fw 1.4.0"],
  ["/addons/TA-parsemaxxing-acme-fw/versions/1.1.0?tab=changelog", "TA-parsemaxxing-acme-fw 1.1.0"],
  ["/addons/TA-parsewright-acme-dns/versions/1.0.1", "TA-parsewright-acme-dns 1.0.1"],
  ["/addons/TA-parsemaxxing-acme-fw/compare?from=1.2.0&to=1.4.0&file=default/props.conf", "Compare TA-parsemaxxing-acme-fw 1.2.0 and 1.4.0"],
  ["/search?q=acme", "Search"],
  ["/setup/continue", "Set up Parsemaxxing"],
  ["/setup/continue?step=sandbox", "Set up Parsemaxxing"],
  ["/setup/continue?step=kek", "Set up Parsemaxxing"],
  ["/setup/continue?step=done", "Set up Parsemaxxing"],
  ["/settings/general", "General"],
  ["/settings/llm", "LLM providers and agents"],
  ["/settings/budgets", "Budgets"],
  ["/settings/data-policies", "Data policies"],
  ["/settings/sandbox", "Sandbox Splunk"],
  ["/settings/users", "Users"],
  ["/settings/api-tokens", "API tokens"],
  ["/settings/audit-log", "Audit log"],
  ["/settings/authentication", "Authentication and LDAP"],
  ["/settings/security-health", "Security health"],
  ["/settings/history", "Settings history"],
  ["/settings/about", "About"],
  ["/me/security", "Account security"],
  ["/environments", "Environments"],
  ["/environments/customers", "Environments"],
  ["/environments/new", "Add environment"],
  ["/environments/globex-prod/overview", "globex-prod"],
  ["/environments/globex-prod/connection", "globex-prod"],
  ["/environments/globex-prod/credentials", "globex-prod"],
  ["/environments/globex-prod/deployment", "globex-prod"],
  ["/environments/globex-prod/sandbox", "globex-prod"],
  ["/environments/globex-prod/data-policy", "globex-prod"],
  ["/environments/globex-prod/history", "globex-prod"],
  ["/environments/globex-prod/danger-zone", "globex-prod"],
  ["/environments/msp-shared-1/clients", "msp-shared-1"],
  ["/environments/initech-offline/connection", "initech-offline"],
  ["/environments/lab/overview", "lab"],
  ["/environments/cim-library", "Environments"],
  ["/environments/cim-library/8.5.1", "Splunk_SA_CIM 8.5.1"],
  ["/environments/cim-library/8.5.1/models/Authentication?dataset=Failed_Authentication", "Authentication"],
  ["/environments/spec-bundles", "Environments"],
  ["/environments/globex-prod/cim", "globex-prod"],
  ["/environments/initech-prod/cim", "initech-prod"],
  ["/environments/globex-offline/cim", "globex-offline"],
  ["/environments/globex-offline/sandbox", "globex-offline"],
  ["/environments/lab/cim", "lab"],
  ["/runs/5b7e0d14", "5b7e0d14"],
  ["/runs/8d02aa71", "8d02aa71"],
  ["/runs/3f9a21c0?phase=approval", "3f9a21c0"],
];

for (const theme of ["light", "dark"] as const) {
  for (const role of ["admin", "viewer"] as const) {
    test(`no serious or critical axe violations in the shell (${role}, ${theme})`, async ({ page, context }) => {
      test.setTimeout(120_000);
      await context.addCookies([{ name: "pmx_theme", value: theme, domain: "localhost", path: "/" }]);
      await mockAccount(page);
      await mockShell(page);
      await mockRun(page, run("awaiting_approval"), LEDGER);
      await mockEnvironments(page, { environments: CIM_ENVS, details: CIM_DETAILS });
      await mockCim(page);
      for (const job of ["5b7e0d14", "8d02aa71", "3f9a21c0"]) await mockCimRun(page, job);
      await signedInAs(page, role);
      for (const [path, heading] of SHELL_PAGES) {
        await page.goto(path);
        await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
        await expect(page.getByRole("heading", { name: heading, level: 1 }), path).toBeVisible();
        await page.waitForLoadState("networkidle");
        expect(await serious(page), `${path} (${theme})`).toEqual([]);
      }
      // The open bell, user menu and search results.
      await page.goto("/runs");
      await page.getByRole("button", { name: /^Needs you/ }).click();
      expect(await serious(page), `bell (${theme})`).toEqual([]);
      await page.getByRole("button", { name: /^Account: / }).click();
      expect(await serious(page), `user menu (${theme})`).toEqual([]);
      await page.getByRole("combobox", { name: "Search runs and add-ons" }).fill("acme");
      await expect(page.getByRole("listbox", { name: "Search results" })).toBeVisible();
      expect(await serious(page), `search (${theme})`).toEqual([]);
    });
  }
}
