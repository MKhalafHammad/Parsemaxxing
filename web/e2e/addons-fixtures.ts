import { createHash } from "node:crypto";

import type { Page, Route } from "@playwright/test";

// Synthetic add-on registry for the Phase 17b screens (docs/ux/screens-addons.md "Fixture").
// Answers in the engine's shapes (api/addons_api.py); stateful, so revert and deprecate show.

export const FW = "TA-parsemaxxing-acme-fw";
export const PROXY = "TA-parsemaxxing-acme-proxy";
export const DNS = "TA-parsewright-acme-dns";
export const XSS_README = "Acme FW add-on.\n<script>alert(1)</script>\n<img src=x onerror=alert(2)>\n";
export const sha = (c: string) => c.repeat(64);
/** A version's package bytes, and their real SHA-256 (the UI hashes what it downloads). */
export const pkg = (app: string, v: string, tested = false) => Buffer.from(`package ${app} ${v}${tested ? " tested" : ""}`);
export const pkgSha = (app: string, v: string, tested = false) => createHash("sha256").update(pkg(app, v, tested)).digest("hex");

type V = {
  version: string;
  parent_version: string | null;
  job_id: string;
  sha256: string;
  test_sha256: string | null;
  approved_by: string | null;
  created_at: string;
  deprecated: { reason: string; by: string; at: string } | null;
  integrity: string;
  regression: string;
  regression_reason?: string;
  changelog: object | null;
};
const ver = (version: string, parent: string | null, c: string, t: string, created: string, extra: Partial<V> = {}): V => ({
  version,
  parent_version: parent,
  job_id: `${c}${t}0job${version.replace(/\./g, "")}`.slice(0, 8),
  sha256: sha(c),
  test_sha256: sha(t),
  approved_by: "Avery",
  created_at: created,
  deprecated: null,
  integrity: "unchecked",
  regression: "ready",
  changelog: parent ? { summary: `update ${parent} -> ${version}`, changes: [] } : { summary: "first version" },
  ...extra,
});
export const DEPRECATION = "Breaks timestamp parsing for Acme FW 7.2 logs";

const props = (v: string) => {
  const n = Number(v.split(".")[1]);
  const lines = ["[acme:fw]", "TIME_PREFIX = ^", n >= 3 ? "TIME_FORMAT = %Y-%m-%dT%H:%M:%S.%3N%z" : "TIME_FORMAT = %Y-%m-%dT%H:%M:%S%z", "KV_MODE = auto"];
  if (n >= 4) lines.push("LOOKUP-actions = acme_fw_actions action OUTPUT action_name", "FIELDALIAS-src = src_ip AS src", "EVAL-vendor_action = lower(action)");
  lines.push("", "[source::acme_fw]", "TRANSFORMS-route = acme_fw_route");
  if (n >= 3) lines.push("SHOULD_LINEMERGE = false");
  return lines.join("\n") + "\n";
};
/** Each version's files: README.txt carries markup (escaping check); 1.4.0 adds a lookup. */
export function files(app: string, v: string): Record<string, string> {
  const out: Record<string, string> = {
    "default/app.conf": `[launcher]\nversion = ${v}\n\n[package]\nid = ${app}\n`,
    "default/props.conf": app === FW ? props(v) : `[acme:${app.split("-").pop()}]\nKV_MODE = auto\n`,
    "default/transforms.conf": "[acme_fw_route]\nREGEX = .\nDEST_KEY = MetaData:Sourcetype\n",
    "metadata/default.meta": "[]\naccess = read : [ * ], write : [ admin ]\nexport = system\n",
    "README.txt": XSS_README,
  };
  if (app === FW && v === "1.4.0") out["lookups/acme_fw_actions.csv"] = "action,action_name\n1,allowed\n2,blocked\n";
  return out;
}
const hex = (s: string) => {
  let h = 0;
  for (const ch of s) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return h.toString(16).padStart(8, "0").repeat(8);
};

export function registry() {
  const reg = {
    [FW]: {
      sourcetype: "acme:fw",
      vendor: "acme",
      product: "fw",
      current: "1.2.0" as string | null,
      updated_at: "2026-11-30T12:00:00Z",
      versions: [
        ver("1.0.0", null, "a", "1", "2026-11-10T12:00:00Z"),
        ver("1.1.0", "1.0.0", "b", "2", "2026-11-15T12:00:00Z", { deprecated: { reason: DEPRECATION, by: "Avery", at: "2026-11-25T12:00:00Z" } }),
        ver("1.2.0", "1.1.0", "c", "3", "2026-11-20T12:00:00Z", { job_id: "3f9a21c0" }),
        ver("1.3.0", "1.2.0", "d", "4", "2026-11-24T12:00:00Z"),
        ver("1.4.0", "1.3.0", "e", "5", "2026-11-28T12:00:00Z", {
          job_id: "7c21d9e0",
          regression: "not_stored",
          regression_reason: "secret found",
          changelog: {
            summary: "Adds an action lookup; changes 3 settings in props.conf.",
            changes: [{ file: "default/props.conf", stanza: "acme:fw", key: "LOOKUP-actions", before: null, after: "acme_fw_actions action OUTPUT action_name", change: "added" }],
          },
        }),
      ],
      events: [
        // The engine's story: 1.4.0 updated from 1.3.0 (lab ran it), then lab reverted to 1.2.0.
        { id: 9, at: "2026-11-30T12:00:00Z", event: "reverted", data: { from: "1.4.0", to: "1.2.0", environment: "lab", by: "Avery" } },
        { id: 8, at: "2026-11-28T12:00:00Z", event: "updated", data: { from: "1.3.0", to: "1.4.0", job: "7c21d9e0" } },
        { id: 7, at: "2026-11-30T12:05:00Z", event: "downloaded", data: { version: "1.2.0" } },
        { id: 6, at: "2026-11-25T12:00:00Z", event: "deprecated", data: { version: "1.1.0", reason: DEPRECATION, by: "Avery" } },
        { id: 5, at: "2026-11-24T12:00:00Z", event: "registered", data: { version: "1.3.0" } },
      ],
    },
    [PROXY]: {
      sourcetype: "acme:proxy",
      vendor: "acme",
      product: "proxy",
      current: "1.2.0" as string | null,
      updated_at: "2026-11-29T12:00:00Z",
      versions: [ver("1.0.0", null, "f", "6", "2026-11-01T12:00:00Z"), ver("1.1.0", "1.0.0", "0", "7", "2026-11-05T12:00:00Z"), ver("1.2.0", "1.0.0", "9", "8", "2026-11-29T12:00:00Z")],
      events: [
        { id: 3, at: "2026-11-29T12:00:00Z", event: "registered", data: { version: "1.2.0" } },
        { id: 2, at: "2026-11-20T12:00:00Z", event: "reverted", data: { from: "1.1.0", to: "1.0.0", environment: "lab", by: "Avery" } },
      ],
    },
    [DNS]: {
      sourcetype: "acme:dns",
      vendor: "acme",
      product: "dns",
      current: "1.0.1" as string | null,
      updated_at: "2026-10-01T12:00:00Z",
      versions: [
        ver("1.0.0", null, "7", "x", "2026-09-01T12:00:00Z", { approved_by: null, test_sha256: null, changelog: null, regression: "none", integrity: "missing", job_id: "aa11bb22" }),
        ver("1.0.1", "1.0.0", "8", "x", "2026-10-01T12:00:00Z", { approved_by: null, test_sha256: null, changelog: null, regression: "none", integrity: "failed", job_id: "cc33dd44" }),
      ],
      events: [{ id: 1, at: "2026-10-02T12:00:00Z", event: "integrity_failed", data: { version: "1.0.1", kind: "promoted", sha256: sha("8") } }],
    },
  };
  for (const [app, x] of Object.entries(reg))
    for (const v of x.versions) {
      v.sha256 = pkgSha(app, v.version);
      if (v.test_sha256) v.test_sha256 = pkgSha(app, v.version, true);
    }
  return reg;
}

/** The engine's compare (ta_store/diff.py) over the fixture files, in either order. */
function compare(filesOf: typeof files, app: string, from: string, to: string) {
  const a = filesOf(app, from);
  const b = filesOf(app, to);
  const out = { from, to, files: [] as object[], confs: {} as Record<string, object[]>, text: {} as Record<string, object[]> };
  const parse = (t: string) => {
    const r: Record<string, Record<string, string>> = {};
    let s = "default";
    for (const l of t.split("\n")) {
      const h = /^\[(.*)\]$/.exec(l);
      if (h) r[(s = h[1]!)] ??= {};
      else if (l.includes("=")) (r[s] ??= {})[l.split("=")[0]!.trim()] = l.slice(l.indexOf("=") + 1).trim();
    }
    return r;
  };
  for (const path of [...new Set([...Object.keys(a), ...Object.keys(b)])].sort()) {
    const x = a[path];
    const y = b[path];
    const status = x === undefined ? "added" : y === undefined ? "removed" : x === y ? "same" : "changed";
    out.files.push({ path, status });
    if (status === "same") continue;
    if (path.endsWith(".conf")) {
      const o = parse(x ?? "");
      const n = parse(y ?? "");
      const rows: object[] = [];
      for (const st of [...new Set([...Object.keys(o), ...Object.keys(n)])].sort())
        for (const k of [...new Set([...Object.keys(o[st] ?? {}), ...Object.keys(n[st] ?? {})])].sort()) {
          const f = o[st]?.[k] ?? null;
          const t = n[st]?.[k] ?? null;
          if (f !== t) rows.push({ stanza: st, key: k, status: f === null ? "added" : t === null ? "removed" : "changed", from: f, to: t });
        }
      out.confs[path] = rows;
    }
    // Naive line alignment: enough for the fixture (same, change, add, remove).
    const xl = x === undefined ? [] : x.replace(/\n$/, "").split("\n");
    const yl = y === undefined ? [] : y.replace(/\n$/, "").split("\n");
    const rows: object[] = [];
    for (let i = 0; i < Math.max(xl.length, yl.length); i++) {
      const f = xl[i];
      const t = yl[i];
      const op = f === undefined ? "add" : t === undefined ? "remove" : f === t ? "same" : "change";
      rows.push({ op, from_no: f === undefined ? null : i + 1, to_no: t === undefined ? null : i + 1, from: f ?? null, to: t ?? null });
    }
    out.text[path] = rows;
  }
  return out;
}

export type AddonCalls = { method: string; path: string; body: Record<string, unknown> }[];

/** Mock every /addons read and write. `empty`: no add-ons. `integrityOnRevert`: a 409 on revert. */
export async function mockAddons(page: Page, opts: { empty?: boolean; integrityOnRevert?: boolean; missingOnRevert?: boolean; xss?: string; tamper?: boolean } = {}) {
  const reg: Record<string, ReturnType<typeof registry>[typeof FW]> = opts.empty ? {} : registry();
  // `xss`: markup in every engine string these screens show (reasons, changelog, vendor, events, files).
  if (opts.xss) {
    const fw = reg[FW]!;
    fw.vendor = opts.xss;
    fw.versions[1]!.deprecated = { reason: opts.xss, by: opts.xss, at: "2026-11-25T12:00:00Z" };
    fw.versions[4]!.changelog = { summary: opts.xss, changes: [{ file: "default/props.conf", stanza: opts.xss, key: opts.xss, before: null, after: opts.xss, change: "added" }] };
    fw.versions[4]!.regression_reason = opts.xss;
    fw.events.unshift({ id: 50, at: "2026-11-26T12:00:00Z", event: "deprecated", data: { version: "1.1.0", reason: opts.xss, by: opts.xss } });
  }
  const filesOf = (app: string, v: string) => {
    const f = files(app, v);
    if (opts.xss && v === "1.4.0") f["default/props.conf"] += `
[${opts.xss}]
EVAL-x = ${opts.xss}
`;
    return f;
  };
  const calls: AddonCalls = [];
  const row = (app: string) => {
    const r = reg[app]!;
    return r.versions.map((v) => ({ ...v, current: v.version === r.current, version: v.version }));
  };
  const latest = (app: string) => reg[app]!.versions.map((v) => v.version).sort((a, b) => (a < b ? 1 : -1))[0];
  await page.route(
    (url) => url.pathname.startsWith("/api/engine/addons"),
    (r: Route) => {
      const req = r.request();
      const url = new URL(req.url());
      const path = decodeURIComponent(url.pathname.replace("/api/engine", ""));
      const body = JSON.parse(req.postData() || "{}");
      calls.push({ method: req.method(), path, body });
      const json = (j: unknown, status = 200) => r.fulfill({ status, json: j });
      const err = (status: number, message: string) => json({ error: { code: "conflict", message, request_id: "req-e2e-1" }, detail: message }, status);
      const item = ([app, x]: [string, (typeof reg)[string]]) => ({
            app,
            sourcetype: x.sourcetype,
            vendor: x.vendor,
            product: x.product,
            current_version: x.current,
            latest_version: latest(app),
            versions: x.versions.map((v) => v.version),
            legacy_name: app.startsWith("TA-parsewright-"),
            integrity: x.versions.some((v) => v.integrity === "failed" || v.integrity === "missing") ? "attention" : "ok",
            deprecated_count: x.versions.filter((v) => v.deprecated).length,
            updated_at: x.updated_at,
          });
      if (path === "/addons") return json({ addons: Object.entries(reg).map(item), total: Object.keys(reg).length, limit: 100, offset: 0 });
      if (path === "/addons/migration")
        return json({ counts: { stored: 9, missing: 1, mismatch: 0, pending: 0 }, versions: [{ app: DNS, version: "1.0.0", result: "missing", at: "2026-11-01T12:00:00Z" }, { app: FW, version: "1.0.0", result: "stored", at: "2026-11-01T12:00:00Z" }], last_run: "2026-11-01T12:00:00Z" });
      const one = /^\/addons\/([^/]+)$/.exec(path);
      if (one) return reg[one[1]!] ? json(item([one[1]!, reg[one[1]!]!])) : err(404, "no such add-on");
      const m = /^\/addons\/([^/]+)\/(versions|compare)(?:\/([^/]+)(?:\/(.*))?)?$/.exec(path);
      const app = m?.[1] ?? "";
      const x = reg[app];
      if (!m || !x) return err(404, "no such add-on");
      if (m[2] === "compare") return json(compare(filesOf, app, url.searchParams.get("from")!, url.searchParams.get("to")!));
      if (!m[3]) return json({ versions: [...row(app)].reverse(), events: x.events });
      const v = x.versions.find((y) => y.version === m[3]);
      if (!v) return err(404, "no such version of this add-on");
      const rest = m[4] ?? "";
      const broken = v.integrity === "failed" ? "integrity failed" : v.integrity === "missing" ? "package missing" : "";
      if (req.method() === "POST") {
        if (rest === "revert") {
          if (opts.integrityOnRevert) return err(409, "integrity failed");
          if (opts.missingOnRevert) return err(409, "package missing");
          if (v.deprecated && body.confirm !== v.version) return err(409, "type the version to confirm");
          const previous = x.current;
          x.current = v.version;
          x.events.unshift({ id: 100 + calls.length, at: new Date().toISOString(), event: "reverted", data: { from: previous!, to: v.version, environment: "lab", by: "Avery" } });
          return json({ app, version: v.version, current_version: v.version, previous_version: previous });
        }
        if (rest === "deprecate") v.deprecated = { reason: String(body.reason), by: "Avery", at: new Date().toISOString() };
        if (rest === "undeprecate") v.deprecated = null;
        return json({ app, version: v.version, deprecated: rest === "deprecate", changed: true });
      }
      if (rest === "sha256sums") return r.fulfill({ status: 200, contentType: "text/plain", body: `${v.sha256}  ${app}-${v.version}.tgz\n${v.test_sha256 ?? ""}  ${app}-${v.version}-tested.tgz\n` });
      if (broken) return err(409, broken);
      const fs = filesOf(app, v.version);
      if (!rest)
        return json({
          ...row(app).find((y) => y.version === v.version),
          files: Object.entries(fs).map(([p, t]) => ({ path: p, size: t.length, sha256: hex(p + t) })),
          packages: [{ kind: "promoted", sha256: v.sha256, size: 2048 }, ...(v.test_sha256 ? [{ kind: "tested", sha256: v.test_sha256, size: 2048 }] : [])],
        });
      if (rest === "download") {
        const tested = url.searchParams.get("package") === "tested";
        return r.fulfill({
          status: 200,
          contentType: "application/gzip",
          headers: { "content-disposition": `attachment; filename="${app}-${v.version}${tested ? "-tested" : ""}.tgz"`, "x-parsemaxxing-sha256": tested ? v.test_sha256! : v.sha256 },
          body: opts.tamper ? Buffer.from("tampered bytes") : pkg(app, v.version, tested),
        });
      }
      if (rest.startsWith("files/")) {
        const p = rest.slice(6);
        const t = fs[p];
        if (t === undefined) return err(404, "no such file in this version");
        const kind = p.endsWith(".conf") ? "conf" : p.endsWith(".csv") ? "csv" : "text";
        return json({ path: p, size: t.length, sha256: hex(p + t), text: t, binary: false, kind, ...(kind === "csv" ? { rows: t.trim().split("\n").map((l) => l.split(",")) } : {}) });
      }
      return err(404, "not found");
    },
  );
  return calls;
}
