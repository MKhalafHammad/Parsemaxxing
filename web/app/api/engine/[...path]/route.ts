// Server-side proxy to the engine. The browser never learns ENGINE_URL, and only these paths
// and methods pass. State changes must come from this app's own pages: a same-origin Origin
// and the custom header are both required, and the engine checks its header again.
import { timingSafeEqual } from "node:crypto";
import { readFileSync } from "node:fs";

import { NextRequest } from "next/server";

import { errorResponse } from "@/lib/error-envelope";
import { allowedHost, allowedOrigin } from "@/lib/hosts";

const ENGINE_URL = process.env.ENGINE_URL ?? "http://127.0.0.1:8080";
const JOB = "[a-z0-9]{4,16}";
const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const GROUP = "[a-z][a-z0-9_]{0,62}";
const PROVIDER = "[a-z0-9][a-z0-9_-]{0,62}"; // engine llm/types.py Provider.id
const ENV = "[a-z0-9][a-z0-9_-]{0,62}"; // engine settings Scope name, environments.id
const CUSTOMER = "[a-z0-9][a-z0-9-]{1,31}"; // engine CustomerId
const APP = "TA-(parsemaxxing|parsewright)-[a-z0-9_:-]{1,100}"; // engine api/addons_api.py APP_RE
const VERSION = "[0-9]{1,6}\\.[0-9]{1,6}\\.[0-9]{1,6}"; // VERSION_RE
const FILE = "[A-Za-z0-9_.-]{1,100}(/[A-Za-z0-9_.-]{1,100}){0,3}"; // a package member; the engine matches its file list
const CIM_VERSION = "[0-9]{1,3}\\.[0-9]{1,4}\\.[0-9]{1,4}"; // engine api/cim_api.py CIM_VERSION_RE
const DM = "[A-Za-z][A-Za-z0-9_]{0,99}"; // MODEL_RE
const AGENT = "(profiler|index_time|extraction|cim_mapper|router|drift_analyst)";
const SESSION_COOKIE = "__Host-pmx_session";
const ROUTES: { method: string; pattern: RegExp }[] = [
  { method: "GET", pattern: /^runs$/ },
  { method: "GET", pattern: new RegExp(`^runs/${JOB}$`) },
  { method: "GET", pattern: new RegExp(`^runs/${JOB}/(events|stream|package|masked-regression)$`) },
  { method: "GET", pattern: /^admin\/status$/ },
  { method: "GET", pattern: /^tas$/ },
  { method: "POST", pattern: /^uploads$/ },
  { method: "POST", pattern: new RegExp(`^runs/${JOB}/(profile|approve|reject)$`) },
  { method: "POST", pattern: /^admin\/kill$/ },
  // Phase 13 auth: setup, sign-in, own account, sessions, tokens, users (admin), audit log.
  { method: "GET", pattern: /^(setup|audit|auth\/(me|sessions|tokens|users))$/ },
  { method: "POST", pattern: /^(setup|auth\/(login|login\/mfa|logout|password|tokens|users|sessions\/revoke-all))$/ },
  { method: "POST", pattern: /^auth\/mfa\/(enrol|confirm|disable|recovery-codes)$/ },
  { method: "POST", pattern: new RegExp(`^auth/(sessions|tokens)/${UUID}/revoke$`) },
  { method: "POST", pattern: new RegExp(`^auth/users/${UUID}/(role|disable|enable|sessions/revoke)$`) },
  // Phase 14 directory (LDAP) settings and tests (admin).
  { method: "GET", pattern: /^auth\/ldap$/ },
  { method: "PUT", pattern: /^auth\/ldap$/ },
  { method: "POST", pattern: /^auth\/ldap\/(ca-bundle|test-connection|test-user-lookup)$/ },
  // Phase 15 app shell: settings, setup checklist, Security health, About, Needs you, search.
  { method: "GET", pattern: /^(setup\/status|security\/health|about|needs-you|search)$/ },
  { method: "GET", pattern: new RegExp(`^settings/${GROUP}$`) }, // also groups, history, export
  { method: "PUT", pattern: new RegExp(`^settings/${GROUP}$`) },
  { method: "POST", pattern: /^settings\/(import\/(plan|apply)|(llm|splunk)\/test)$/ },
  { method: "POST", pattern: /^(setup\/kek-backup-acknowledged|security\/health\/verify|auth\/session\/extend)$/ },
  { method: "POST", pattern: new RegExp(`^auth/users/${UUID}/(mfa/reset|unlock)$`) },
  // Phase 16 LLM providers, per-agent models and use today.
  { method: "GET", pattern: /^llm\/(presets|providers|agents|usage)$/ },
  { method: "POST", pattern: /^llm\/providers$/ },
  { method: "PUT", pattern: new RegExp(`^llm/providers/${PROVIDER}$`) },
  { method: "DELETE", pattern: new RegExp(`^llm/providers/${PROVIDER}$`) },
  { method: "POST", pattern: new RegExp(`^llm/providers/${PROVIDER}/test$`) },
  { method: "PUT", pattern: new RegExp(`^llm/agents/${AGENT}$`) },
  // Phase 17 customers, environments, nodes and their write-only credentials.
  { method: "GET", pattern: /^(environments|customers)$/ },
  { method: "GET", pattern: new RegExp(`^(environments/${ENV}(/(credentials|indexes|role-script))?|customers/${CUSTOMER})$`) },
  { method: "POST", pattern: /^(environments|customers)$/ },
  { method: "POST", pattern: new RegExp(`^environments/${ENV}/(test|discover|discover/confirm|nodes|nodes/${UUID}/test)$`) },
  { method: "PUT", pattern: new RegExp(`^(environments/${ENV}(/(customers/${CUSTOMER}|nodes/${UUID}(/credentials/(search_token|deploy_token))?))?|customers/${CUSTOMER})$`) },
  { method: "DELETE", pattern: new RegExp(`^(environments/${ENV}(/(customers/${CUSTOMER}|nodes/${UUID}(/credentials/(search_token|deploy_token))?))?|customers/${CUSTOMER})$`) },
  // Phase 17b add-on versions: reads (downloads are binary, passed through), deprecate and revert (admin).
  { method: "GET", pattern: /^addons(\/migration)?$/ },
  { method: "GET", pattern: new RegExp(`^addons/${APP}(/(versions|compare))?$`) },
  { method: "GET", pattern: new RegExp(`^addons/${APP}/versions/${VERSION}(/(download|sha256sums|files/${FILE}))?$`) },
  { method: "POST", pattern: new RegExp(`^addons/${APP}/versions/${VERSION}/(deprecate|undeprecate|revert)$`) },
  // Phase 17c CIM library, an environment's CIM, spec bundles (uploads are multipart, admin).
  { method: "GET", pattern: new RegExp(`^(cim/library(/${CIM_VERSION}(/models/${DM})?)?|specs|environments/${ENV}/cim)$`) },
  { method: "POST", pattern: new RegExp(`^(cim/library|specs|specs/collect|environments/${ENV}/cim/(refresh|install))$`) },
  { method: "PUT", pattern: new RegExp(`^environments/${ENV}/cim$`) },
];

// Request bodies that pass proxy.ts are capped by Next (10 MB). These routes are excluded from it
// and stream here, counted against the engine's own limits (api/app.py MAX_BODY, MAX_ARCHIVE_BODY).
const MiB = 1024 * 1024;
const BODY_CAPS: [RegExp, number][] = [
  [/^(cim\/library|specs)$/, 64 * MiB + 64 * 1024],
  [/^uploads$/, 31 * MiB],
];
class TooLarge extends Error {}

/** The request body as a stream that errors once more than `cap` bytes have passed. */
function capped(body: ReadableStream<Uint8Array<ArrayBuffer>>, cap: number): ReadableStream<Uint8Array<ArrayBuffer>> {
  let seen = 0;
  return body.pipeThrough(
    new TransformStream<Uint8Array<ArrayBuffer>, Uint8Array<ArrayBuffer>>({
      transform(chunk, controller) {
        seen += chunk.byteLength;
        if (seen > cap) controller.error(new TooLarge());
        else controller.enqueue(chunk);
      },
    }),
  );
}

// The https proxy proves it set X-Forwarded-For by sending this secret as X-Pmx-Hop. Read once;
// with no file, X-Forwarded-For is never passed on (a client could have sent it).
let hopSecret: Buffer | null | undefined;
function trustedHop(sent: string | null): boolean {
  if (hopSecret === undefined) {
    try {
      const v = readFileSync(process.env.PMX_PROXY_HOP_FILE || "", "utf8").trim();
      hopSecret = v ? Buffer.from(v) : null;
    } catch {
      hopSecret = null;
    }
  }
  if (!hopSecret || !sent) return false;
  const got = Buffer.from(sent);
  return got.length === hopSecret.length && timingSafeEqual(got, hopSecret);
}

async function forward(req: NextRequest, path: string[]): Promise<Response> {
  // Segments arrive decoded: an encoded separator or dot segment is refused, not interpreted.
  const raw = new URL(req.url).pathname;
  if (
    /\/\/|%2f|%5c/i.test(raw) ||
    path.some((seg) => /[/\\]/.test(seg) || seg === "." || seg === ".." || seg === "")
  ) {
    return errorResponse(404, "not_found", "not found");
  }
  const target = path.join("/");
  if (!ROUTES.some((r) => r.method === req.method && r.pattern.test(target))) {
    return errorResponse(404, "not_found", "not found");
  }
  // Defence in depth with proxy.ts: a known Host on every request, and for state changes the
  // custom header plus an Origin from the fixed list (never one derived from Host).
  if (!allowedHost(req.headers.get("host"))) {
    return errorResponse(421, "misdirected_request", "unknown host");
  }
  if (req.method !== "GET") {
    if (req.headers.get("x-parsemaxxing") !== "1" || !allowedOrigin(req.headers.get("origin"))) {
      return errorResponse(403, "forbidden", "cross-site request refused");
    }
  }
  const headers: Record<string, string> = { "X-Parsemaxxing": "1" };
  for (const h of ["content-type", "content-length", "last-event-id"]) {
    const v = req.headers.get(h);
    if (v) headers[h] = v;
  }
  // A poll says so, and the engine does not count it as activity (idle timeout). Reads only.
  if (req.method === "GET" && req.headers.get("x-pmx-background") === "1") headers["X-Pmx-Background"] = "1";
  // Only the session cookie goes upstream (no other cookie of this host), with the browser's
  // Origin (the engine checks it again on cookie-bearing state changes) and the client IP.
  const session = req.cookies.get(SESSION_COOKIE)?.value;
  if (session && /^[A-Za-z0-9_.~+/=-]{1,512}$/.test(session)) headers.cookie = `${SESSION_COOKIE}=${session}`;
  const origin = req.headers.get("origin");
  if (origin && allowedOrigin(origin)) headers.origin = origin;
  // The client IP only when the request came through the https proxy (X-Pmx-Hop matches);
  // X-Pmx-Hop itself is never sent upstream.
  const ip = trustedHop(req.headers.get("x-pmx-hop")) ? req.headers.get("x-forwarded-for")?.split(",").pop()?.trim() : undefined;
  if (ip && /^[0-9A-Fa-f:.]{2,45}$/.test(ip)) headers["x-forwarded-for"] = ip;
  const url = `${ENGINE_URL}/${target}${req.nextUrl.search}`;
  const cap = req.method === "POST" ? BODY_CAPS.find(([re]) => re.test(target))?.[1] : undefined;
  if (cap !== undefined && Number(req.headers.get("content-length") ?? 0) > cap) {
    return errorResponse(413, "payload_too_large", "request body too large");
  }
  let body = req.method === "GET" ? undefined : req.body;
  if (body && cap !== undefined) body = capped(body, cap);
  let upstream: Response;
  try {
    upstream = await fetch(url, {
      method: req.method,
      headers,
      body,
      // @ts-expect-error Node fetch needs this to stream a request body
      duplex: "half",
      cache: "no-store",
      redirect: "manual",
      signal: req.signal,
    });
  } catch (e) {
    if (e instanceof TooLarge || (e instanceof Error && e.cause instanceof TooLarge)) return errorResponse(413, "payload_too_large", "request body too large");
    return errorResponse(502, "bad_gateway", "the engine is not reachable");
  }
  const out = new Headers();
  for (const h of ["content-type", "content-disposition", "cache-control", "x-request-id", "retry-after", "x-parsemaxxing-sha256"]) {
    const v = upstream.headers.get(h);
    if (v) out.set(h, v);
  }
  for (const c of upstream.headers.getSetCookie()) out.append("set-cookie", c); // unchanged
  if (target.endsWith("/stream")) out.set("X-Accel-Buffering", "no");
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

type Ctx = { params: Promise<{ path: string[] }> };
export async function GET(req: NextRequest, ctx: Ctx) {
  return forward(req, (await ctx.params).path);
}
export async function POST(req: NextRequest, ctx: Ctx) {
  return forward(req, (await ctx.params).path);
}
export async function PUT(req: NextRequest, ctx: Ctx) {
  return forward(req, (await ctx.params).path);
}
export async function DELETE(req: NextRequest, ctx: Ctx) {
  return forward(req, (await ctx.params).path);
}
export const dynamic = "force-dynamic";
