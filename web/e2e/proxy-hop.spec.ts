import { createServer, request as httpRequest, type IncomingHttpHeaders, type Server } from "node:http";

import { expect, test } from "@playwright/test";

// The second web server (playwright.config.ts) forwards to this echo engine, which records the
// headers it receives. Only a request with the right X-Pmx-Hop passes X-Forwarded-For on.
const HOP = "e2e-test-hop-not-a-secret";
let engine: Server;
let seen: IncomingHttpHeaders = {};
let received = 0; // body bytes of the last request

test.beforeAll(async () => {
  engine = createServer((req, res) => {
    seen = req.headers;
    received = 0;
    req.on("data", (c: Buffer) => (received += c.length));
    req.on("end", () => {
      res.setHeader("content-type", "application/json");
      res.end("[]");
    });
  });
  await new Promise<void>((ok) => engine.listen(3199, "127.0.0.1", ok));
});
test.afterAll(() => new Promise<void>((ok) => engine.close(() => ok())));

async function forwarded(request: import("@playwright/test").APIRequestContext, headers: Record<string, string>) {
  seen = {};
  const r = await request.get("http://localhost:3101/api/engine/runs", { headers });
  expect(r.status()).toBe(200);
  return seen;
}

test("a client-sent X-Forwarded-For is not forwarded without the proxy's hop secret", async ({ request }) => {
  for (const headers of <Record<string, string>[]>[
    { "X-Forwarded-For": "203.0.113.7" },
    { "X-Forwarded-For": "203.0.113.7", "X-Pmx-Hop": "wrong" },
    { "X-Forwarded-For": "203.0.113.7", "X-Pmx-Hop": HOP + "x" },
    { "X-Forwarded-For": "203.0.113.7", "X-Pmx-Hop": "" },
  ]) {
    const h = await forwarded(request, headers);
    expect(h["x-forwarded-for"], JSON.stringify(headers)).toBeUndefined();
    expect(h["x-pmx-hop"]).toBeUndefined();
  }
});

test("with the right hop secret the last X-Forwarded-For hop is forwarded, the secret is not", async ({ request }) => {
  const h = await forwarded(request, { "X-Forwarded-For": "198.51.100.1, 203.0.113.7", "X-Pmx-Hop": HOP });
  expect(h["x-forwarded-for"]).toBe("203.0.113.7");
  expect(h["x-pmx-hop"]).toBeUndefined();
});

test("X-Pmx-Background passes only on a GET and only as exactly 1", async ({ request }) => {
  expect((await forwarded(request, { "X-Pmx-Background": "1" }))["x-pmx-background"]).toBe("1");
  for (const v of ["0", "true", "1, 1", " 1x"]) {
    expect((await forwarded(request, { "X-Pmx-Background": v }))["x-pmx-background"], v).toBeUndefined();
  }
  seen = {};
  const post = await request.post("http://localhost:3101/api/engine/auth/session/extend", {
    headers: { Origin: "http://localhost:3101", "X-Parsemaxxing": "1", "X-Pmx-Background": "1" },
    data: {},
  });
  expect(post.status()).toBe(200);
  expect(seen["x-pmx-background"]).toBeUndefined(); // a state change is always activity
});

// Upload routes skip proxy.ts (no 10 MB in-memory copy) and stream, counted per route (appsec P17c-M3).
const SAME = { Origin: "http://localhost:3101", "X-Parsemaxxing": "1", "content-type": "application/octet-stream" };

test("large uploads reach the engine whole, streamed past proxy.ts", async ({ request }) => {
  for (const [path, size] of [["cim/library", 20 * 1024 * 1024], ["specs", 12 * 1024 * 1024], ["uploads", 12 * 1024 * 1024]] as const) {
    received = 0;
    const r = await request.post(`http://localhost:3101/api/engine/${path}`, { headers: SAME, data: Buffer.alloc(size, 0x61) });
    expect(r.status(), path).toBe(200);
    expect(received, path).toBe(size);
  }
  // The checks of route.ts still apply on these routes.
  expect((await request.post("http://localhost:3101/api/engine/cim/library", { headers: { ...SAME, Origin: "https://evil.example.com" }, data: "x" })).status()).toBe(403);
  expect((await request.post("http://localhost:3101/api/engine/cim/library", { headers: { ...SAME, Host: "rebind.attacker.example:3101" }, data: "x" })).status()).toBe(421);
});

test("an upload over its cap is refused with 413: by Content-Length, or counted while streaming", async ({ request }) => {
  seen = {};
  const big = await request.post("http://localhost:3101/api/engine/uploads", { headers: SAME, data: Buffer.alloc(32 * 1024 * 1024, 0x61) });
  expect(big.status()).toBe(413);
  expect(seen).toEqual({}); // never forwarded
  // Chunked (no Content-Length): the byte count stops it.
  const status = await new Promise<number>((ok, fail) => {
    const req = httpRequest({ host: "127.0.0.1", port: 3101, path: "/api/engine/cim/library", method: "POST", headers: { ...SAME, Host: "localhost:3101", "transfer-encoding": "chunked" } }, (res) => (res.resume(), ok(res.statusCode ?? 0)));
    req.on("error", fail);
    const chunk = Buffer.alloc(1024 * 1024, 0x61);
    let sent = 0;
    const pump = () => {
      while (sent < 70) {
        sent++;
        if (!req.write(chunk)) return void req.once("drain", pump);
      }
      req.end();
    };
    pump();
  });
  expect(status).toBe(413);
});
