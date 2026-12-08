import { expect, test, type APIResponse } from "@playwright/test";

// The real Next.js server and proxy (no mocks): refusals happen before anything reaches the
// engine. ENGINE_URL points at a closed port, so a request that IS forwarded gets 502.
const SAME = { Origin: "http://localhost:3100", "X-Parsemaxxing": "1" };
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** The proxy's own refusals use the engine's error envelope, with a fresh request id in the body and header. */
async function envelope(r: APIResponse, code: string, message: string) {
  const body = await r.json();
  expect(body).toEqual({ error: { code, message, request_id: expect.stringMatching(UUID) }, detail: message });
  expect(r.headers()["x-request-id"]).toBe(body.error.request_id);
  return body.error.request_id as string;
}

test("DNS rebinding: an unknown Host is refused on pages and the API", async ({ request }) => {
  for (const path of ["/", "/runs/abcd1234", "/api/engine/runs", "/api/engine/admin/status"]) {
    const r = await request.get(path, { headers: { Host: "rebind.attacker.example:3100" } });
    expect(r.status(), path).toBe(421);
  }
  const post = await request.post("/api/engine/runs/abcd1234/approve", {
    headers: { ...SAME, Host: "rebind.attacker.example:3100", Origin: "http://rebind.attacker.example:3100" },
    data: { sha256: "a".repeat(64) },
  });
  expect(post.status()).toBe(421);
  await envelope(post, "misdirected_request", "unknown host");
});

test("cross-site state changes are refused", async ({ request }) => {
  const data = { sha256: "a".repeat(64) };
  const noHeader = await request.post("/api/engine/runs/abcd1234/approve", { headers: { Origin: SAME.Origin }, data });
  expect(noHeader.status()).toBe(403);
  await envelope(noHeader, "forbidden", "cross-site request refused");
  const foreign = await request.post("/api/engine/runs/abcd1234/approve", {
    headers: { ...SAME, Origin: "https://evil.example.com" },
    data,
  });
  expect(foreign.status()).toBe(403);
  const noOrigin = await request.post("/api/engine/runs/abcd1234/approve", { headers: { "X-Parsemaxxing": "1" }, data });
  expect(noOrigin.status()).toBe(403);
  // Positive control: the same request from the UI's own origin is forwarded (closed engine: 502).
  const ok = await request.post("/api/engine/runs/abcd1234/approve", { headers: SAME, data });
  expect(ok.status()).toBe(502);
  await envelope(ok, "bad_gateway", "the engine is not reachable");
});

test("only allowlisted engine paths are forwarded, however they are spelled", async ({ request }) => {
  const paths = ["admin%2F..%2Fruns", "runs/ABC", "docs", "runs/abcd1234/record", "openapi.json",
    "runs/abcd1234%2Fapprove", "runs%2Fabcd1234%2Fapprove", "RUNS/abcd1234/approve"];
  // ("runs//x/approve" is collapsed to "runs/x/approve" before any app code sees it: the same
  // allowlisted endpoint, so it is not tested as a bypass.)
  for (const path of paths) {
    expect((await request.get(`/api/engine/${path}`)).status(), `GET ${path}`).toBe(404);
    expect((await request.post(`/api/engine/${path}`, { headers: SAME })).status(), `POST ${path}`).toBe(404);
  }
  expect((await request.get("/api/engine/runs")).status()).toBe(502); // allowlisted: forwarded
  await envelope(await request.get("/api/engine/docs"), "not_found", "not found");
});

test("every proxy error gets its own request id, never one supplied by the client", async ({ request }) => {
  const headers = { "X-Request-ID": "client-chosen-id" };
  const a = await envelope(await request.get("/api/engine/runs", { headers }), "bad_gateway", "the engine is not reachable");
  const b = await envelope(await request.get("/api/engine/runs", { headers }), "bad_gateway", "the engine is not reachable");
  expect(a).not.toBe(b);
});

test("pages and the API carry security headers, with a nonce instead of unsafe-inline", async ({ request }) => {
  const page = await request.get("/");
  const csp = page.headers()["content-security-policy"] ?? "";
  expect(csp).toMatch(/script-src 'self' 'nonce-[A-Za-z0-9+/=]+' 'strict-dynamic'/);
  expect(csp).not.toContain("script-src 'self' 'unsafe-inline'");
  expect(csp).toContain("frame-ancestors 'none'");
  expect(page.headers()["x-frame-options"]).toBe("DENY");
  expect(page.headers()["x-powered-by"]).toBeUndefined();
  const second = (await request.get("/")).headers()["content-security-policy"];
  expect(second).not.toBe(csp); // a fresh nonce per request
  const api = await request.get("/api/engine/runs");
  expect(api.headers()["x-content-type-options"]).toBe("nosniff");
});

test("a page without a session cookie redirects to sign-in; (auth) pages and the API do not", async ({ playwright }) => {
  const anon = await playwright.request.newContext({ baseURL: "http://localhost:3100", storageState: { cookies: [], origins: [] } });
  const r = await anon.get("/runs/abcd1234?phase=cim", { maxRedirects: 0 });
  expect(r.status()).toBe(307);
  expect(r.headers()["location"]).toMatch(/\/login\?next=%2Fruns%2Fabcd1234%3Fphase%3Dcim$/);
  for (const path of ["/login", "/login/mfa", "/login/recovery", "/setup", "/mfa/enrol"]) {
    expect((await anon.get(path, { maxRedirects: 0 })).status(), path).toBe(200);
  }
  expect((await anon.get("/api/engine/auth/me", { maxRedirects: 0 })).status()).toBe(502); // forwarded
  await anon.dispose();
});

test("the auth routes are allowlisted with their methods and id shapes", async ({ request }) => {
  const id = "00000000-0000-4000-8000-000000000001";
  const forwarded = [
    ["GET", "setup"], ["POST", "setup"], ["POST", "auth/login"], ["POST", "auth/login/mfa"], ["POST", "auth/logout"],
    ["GET", "auth/me"], ["POST", "auth/password"], ["POST", "auth/mfa/enrol"], ["POST", "auth/mfa/confirm"],
    ["POST", "auth/mfa/disable"], ["POST", "auth/mfa/recovery-codes"], ["GET", "auth/sessions"],
    ["POST", `auth/sessions/${id}/revoke`], ["POST", "auth/sessions/revoke-all"], ["GET", "auth/tokens"],
    ["POST", "auth/tokens"], ["POST", `auth/tokens/${id}/revoke`], ["GET", "auth/users"], ["POST", "auth/users"],
    ["POST", `auth/users/${id}/role`], ["POST", `auth/users/${id}/disable`], ["POST", `auth/users/${id}/enable`],
    ["POST", `auth/users/${id}/sessions/revoke`], ["GET", "audit"],
    ["GET", "auth/ldap"], ["PUT", "auth/ldap"], ["POST", "auth/ldap/ca-bundle"], ["POST", "auth/ldap/test-connection"],
    ["POST", "auth/ldap/test-user-lookup"],
    // Phase 15 app shell.
    ["GET", "settings/groups"], ["GET", "settings/history"], ["GET", "settings/export"], ["GET", "settings/llm"],
    ["PUT", "settings/llm"], ["PUT", "settings/splunk"], ["POST", "settings/import/plan"], ["POST", "settings/import/apply"],
    ["POST", "settings/llm/test"], ["POST", "settings/splunk/test"], ["GET", "setup/status"], ["POST", "setup/kek-backup-acknowledged"],
    ["GET", "security/health"], ["POST", "security/health/verify"], ["GET", "about"], ["GET", "needs-you"], ["GET", "search"],
    ["POST", "auth/session/extend"], ["POST", `auth/users/${id}/mfa/reset`], ["POST", `auth/users/${id}/unlock`],
    // Phase 16 LLM providers and agents.
    ["GET", "llm/presets"], ["GET", "llm/providers"], ["GET", "llm/agents"], ["GET", "llm/usage"], ["POST", "llm/providers"],
    ["PUT", "llm/providers/acme-gpt_2"], ["DELETE", "llm/providers/acme-gpt_2"], ["POST", "llm/providers/default/test"],
    ["PUT", "llm/agents/extraction"], ["PUT", "llm/agents/drift_analyst"], ["PUT", "settings/data_policy"], ["GET", "settings/data_policy"],
    // Phase 17 customers, environments, nodes and credentials.
    ["GET", "environments"], ["POST", "environments"], ["GET", "environments/globex-prod"], ["PUT", "environments/globex-prod"],
    ["DELETE", "environments/globex-prod"], ["GET", "environments/globex-prod/credentials"], ["GET", "environments/msp_1/indexes"],
    ["GET", "environments/globex-prod/role-script"], ["POST", "environments/globex-prod/test"], ["POST", "environments/globex-prod/discover"],
    ["POST", "environments/globex-prod/discover/confirm"], ["POST", "environments/globex-prod/nodes"], ["PUT", `environments/globex-prod/nodes/${id}`],
    ["DELETE", `environments/globex-prod/nodes/${id}`], ["POST", `environments/globex-prod/nodes/${id}/test`],
    ["PUT", `environments/globex-prod/nodes/${id}/credentials/search_token`], ["DELETE", `environments/globex-prod/nodes/${id}/credentials/deploy_token`],
    ["PUT", "environments/msp-1/customers/globex"], ["DELETE", "environments/msp-1/customers/globex"],
    ["GET", "customers"], ["POST", "customers"], ["GET", "customers/globex"], ["GET", "customers/g1"], ["PUT", "customers/globex"], ["DELETE", "customers/globex"],
    // Phase 17b add-on versions, and the masked regression set on the approval report.
    ["GET", "runs/abcd1234/masked-regression"],
    ["GET", "addons"], ["GET", "addons/migration"], ["GET", "addons/TA-parsemaxxing-acme-fw"], ["GET", "addons/TA-parsemaxxing-acme-fw/versions"], ["GET", "addons/TA-parsewright-acme-dns/versions"],
    ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0"], ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/files/default/props.conf"],
    ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/files/README.txt"], ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/download?package=tested"],
    ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/sha256sums"], ["GET", "addons/TA-parsemaxxing-acme-fw/compare?from=1.2.0&to=1.4.0"],
    ["POST", "addons/TA-parsemaxxing-acme-fw/versions/1.1.0/deprecate"], ["POST", "addons/TA-parsemaxxing-acme-fw/versions/1.1.0/undeprecate"],
    ["POST", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/revert"],
    // Phase 17c CIM library, an environment's CIM and spec bundles.
    ["GET", "cim/library"], ["GET", "cim/library/8.5.1"], ["GET", "cim/library/8.5.1/models/Authentication"], ["POST", "cim/library"],
    ["GET", "environments/globex-prod/cim"], ["PUT", "environments/globex-prod/cim"], ["POST", "environments/globex-prod/cim/refresh"], ["POST", "environments/lab/cim/install"],
    ["GET", "specs"], ["POST", "specs"], ["POST", "specs/collect"],
  ];
  for (const [method, path] of forwarded) {
    const r = await request.fetch(`/api/engine/${path}`, { method, headers: SAME });
    expect(r.status(), `${method} ${path}`).toBe(502);
  }
  const refused = [
    ["GET", "auth/login"], ["POST", "auth/me"], ["POST", "audit"], ["POST", "auth/users/not-a-uuid/role"],
    ["POST", `auth/users/${id}/delete`], ["POST", "auth/tokens/0000000A-0000-4000-8000-00000000000B/revoke"], ["GET", "health"],
    ["POST", "auth/ldap"], ["PUT", "auth/users"], ["GET", "auth/ldap/test-connection"], ["PUT", "auth/ldap/ca-bundle"],
    ["POST", "auth/ldap/bind-password"],
    ["POST", "settings/llm"], ["PUT", "settings/groups/x"], ["GET", "settings/Llm"], ["GET", "settings/llm/test"],
    ["PUT", "settings/import/plan"], ["GET", "settings/import/apply"], ["GET", "setup/kek-backup-acknowledged"],
    ["POST", "security/health"], ["GET", "security/health/verify"], ["POST", "about"], ["POST", "needs-you"],
    ["POST", "search"], ["GET", "auth/session/extend"], ["POST", "auth/users/not-a-uuid/unlock"], ["POST", `auth/users/${id}/mfa`],
    ["PUT", "llm/providers"], ["DELETE", "llm/providers"], ["GET", "llm/providers/acme"], ["POST", "llm/providers/acme"],
    ["PUT", "llm/providers/Acme"], ["DELETE", "llm/providers/-acme"], ["GET", "llm/providers/acme/test"], ["POST", "llm/usage"],
    ["PUT", "llm/agents/gate"], ["GET", "llm/agents/extraction"], ["POST", "llm/agents/extraction"], ["DELETE", "llm/agents/extraction"],
    ["DELETE", "settings/llm"], ["DELETE", "runs/abcd1234"],
    ["DELETE", "environments"], ["PUT", "environments"], ["GET", "environments/Globex"], ["GET", "environments/-x"], ["POST", "environments/globex-prod"],
    ["GET", "environments/globex-prod/test"], ["GET", "environments/globex-prod/discover"], ["PUT", "environments/globex-prod/credentials"],
    ["GET", `environments/globex-prod/nodes/${id}`], ["PUT", `environments/globex-prod/nodes/${id}/credentials/ssh_key`],
    ["GET", `environments/globex-prod/nodes/${id}/credentials/search_token`], ["POST", `environments/globex-prod/nodes/${id}/credentials/search_token`],
    ["PUT", "environments/globex-prod/nodes/not-a-uuid"], ["PUT", "environments/msp-1/customers/g"], ["POST", "environments/msp-1/customers/globex"],
    ["PUT", "customers"], ["GET", "customers/Globex"], ["GET", "customers/-globex"], ["GET", `customers/${"a".repeat(33)}`], ["POST", "customers/globex"], ["GET", "environments/globex-prod/export"],
    ["POST", "runs/abcd1234/masked-regression"], ["POST", "addons"], ["DELETE", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0"], ["PUT", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0"],
    ["GET", "addons/TA-other-acme-fw/versions"], ["GET", "addons/ta-parsemaxxing-acme-fw/versions"], ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2"],
    ["GET", "addons/TA-parsemaxxing-acme-fw/versions/v1.2.0"], ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/files"],
    ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/files/a/b/c/d/e"], ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/files/default%2Fprops.conf"],
    ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/files/..%2f..%2fetc%2fpasswd"], ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/files/%2e%2e/app.conf"],
    ["GET", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/revert"], ["POST", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/download"],
    ["DELETE", "cim/library/8.5.1"], ["PUT", "cim/library/8.5.1"], ["POST", "cim/library/8.5.1"], ["GET", "cim/library/8.5"], ["GET", "cim/library/v8.5.1"],
    ["GET", "cim/library/8.5.1/models/Auth%2F.."], ["GET", "cim/library/8.5.1/models/_x"], ["GET", "cim/library/8.5.1/download"], ["DELETE", "specs"],
    ["GET", "specs/collect"], ["DELETE", "environments/globex-prod/cim"], ["GET", "environments/globex-prod/cim/refresh"], ["POST", "environments/globex-prod/cim"],
    ["POST", "addons/TA-parsemaxxing-acme-fw/versions/1.2.0/delete"], ["POST", "addons/TA-parsemaxxing-acme-fw/rollback"], ["GET", "addons/TA-parsemaxxing-acme-fw/compare-installed"],
  ];
  // PUT and DELETE are state changes: the same CSRF checks as POST.
  expect((await request.delete("/api/engine/llm/providers/acme", { headers: { Origin: SAME.Origin } })).status()).toBe(403);
  expect((await request.delete("/api/engine/llm/providers/acme", { headers: { ...SAME, Origin: "https://evil.example.com" } })).status()).toBe(403);
  expect((await request.put("/api/engine/auth/ldap", { headers: { Origin: SAME.Origin }, data: {} })).status()).toBe(403);
  expect((await request.put("/api/engine/auth/ldap", { headers: { ...SAME, Origin: "https://evil.example.com" }, data: {} })).status()).toBe(403);
  for (const [method, path] of refused) {
    const r = await request.fetch(`/api/engine/${path}`, { method, headers: SAME });
    expect(r.status(), `${method} ${path}`).toBe(404);
  }
  // A sign-in from another site is refused like any other state change.
  const foreign = await request.post("/api/engine/auth/login", { headers: { ...SAME, Origin: "https://evil.example.com" }, data: {} });
  expect(foreign.status()).toBe(403);
});

test("an over-limit body to a normal route does not take the server down", async ({ request }) => {
  const big = Buffer.alloc(12 * 1024 * 1024, 0x61); // over Next's default 10 MB proxy body limit
  const results = await Promise.all([
    request.post("/login", { headers: { "content-type": "application/octet-stream" }, data: big }),
    request.post("/api/engine/auth/login", { headers: { ...SAME, "content-type": "application/octet-stream" }, data: big }),
    request.post("/api/engine/settings/llm/test", { headers: { ...SAME, "content-type": "application/octet-stream" }, data: big }),
  ]);
  for (const r of results) expect(r.status()).toBeLessThan(600);
  expect((await request.get("/login")).status()).toBe(200); // still serving
  // An upload route answers 413 over its cap before contacting the engine.
  const over = await request.post("/api/engine/specs", { headers: { ...SAME, "content-type": "application/octet-stream" }, data: Buffer.alloc(65 * 1024 * 1024, 0x61) });
  expect(over.status()).toBe(413);
  await envelope(over, "payload_too_large", "request body too large");
});
