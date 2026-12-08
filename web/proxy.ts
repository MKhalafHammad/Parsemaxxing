// Runs before every page and API request (Next.js 16 "proxy", formerly middleware).
// 1. Host allowlist: a DNS-rebinding page arrives with the attacker's host name and is refused
//    before anything renders or reaches the engine (threat T8.5).
// 2. A per-request CSP nonce, so scripts need no 'unsafe-inline' (Next.js attaches the nonce
//    to its own scripts).
// 3. A page outside (auth) with no session cookie goes to /login?next=<this path>. Only the
//    cookie's presence is checked here; the engine decides whether the session is valid.
import { NextResponse, type NextRequest } from "next/server";

import { errorResponse } from "@/lib/error-envelope";
import { allowedHost } from "@/lib/hosts";
import { loginUrl } from "@/lib/next-path";

const SESSION_COOKIE = "__Host-pmx_session";
const OPEN = /^\/(api\/|login(\/|$)|setup$|mfa\/enrol$)/; // (auth) pages and the engine proxy

export function proxy(req: NextRequest) {
  if (!allowedHost(req.headers.get("host"))) {
    return errorResponse(421, "misdirected_request", "unknown host");
  }
  if (!OPEN.test(req.nextUrl.pathname) && !req.cookies.has(SESSION_COOKIE)) {
    return NextResponse.redirect(new URL(loginUrl(req.nextUrl.pathname + req.nextUrl.search), req.url));
  }
  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const csp = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "connect-src 'self'",
    "font-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
  const headers = new Headers(req.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);
  // A malformed percent-encoding would make the router fail (500): the page gets the text with
  // every "%" escaped instead, which no route pattern accepts, so it shows its not-found state.
  let res: NextResponse;
  try {
    decodeURIComponent(req.nextUrl.pathname);
    res = NextResponse.next({ request: { headers } });
  } catch {
    const url = req.nextUrl.clone();
    url.pathname = req.nextUrl.pathname.replace(/%/g, "%25");
    res = NextResponse.rewrite(url, { request: { headers } });
  }
  res.headers.set("Content-Security-Policy", csp);
  return res;
}

// The upload routes are left out: proxy.ts would copy their bodies into memory, capped at the
// default 10 MB and cut silently beyond it (appsec P17c-M3). route.ts streams them instead, with
// its own Host, Origin and header checks and a byte count per route.
export const config = {
  matcher: [{ source: "/((?!_next/static|_next/image|favicon.ico|api/engine/cim/library$|api/engine/specs$|api/engine/uploads$).*)" }],
};
