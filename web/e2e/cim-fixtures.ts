import type { Page, Route } from "@playwright/test";

import { LEDGER, run, sse } from "./fixtures";
import { DETAILS, ENVIRONMENTS, env, node } from "./shell-fixtures";

// Synthetic Phase 17c data (docs/ux/screens-cim.md "Fixture"), in the engine's shapes
// (api/cim_api.py, orchestrator/cim_library.py). Stateful: uploads and choices show after reload.

export const IMG = "<img src=x onerror=alert(1)>";
export const SCRIPT = "<script>alert(2)</script>";
const sha = (c: string) => c.repeat(64);
const ref = (id: string, kind = "production") => ({ id, name: id, kind });
const LAB = ref("lab", "sandbox");

const pkg = (version: string, c: string, models: number, by: string, at: string) => ({ version, sha256: sha(c), size: 3_250_000, models, uploaded_by: by, uploaded_at: at });
const MODEL_NAMES = ["Alerts", "Authentication", "Certificates", "Change", "Data_Access", "DLP", "Email", "Endpoint", "Event_Signatures", "Interprocess_Messaging", "Intrusion_Detection", "Inventory", "JVM", "Malware", "Network_Resolution", "Network_Sessions", "Network_Traffic", "Performance", "Splunk_Audit", "Ticket_Management", "Updates", "Vulnerabilities", "Web", "Databases", "Compute_Inventory", "Risk"];

/** Expected values of Authentication's `action`: more than 8, so "+N more" shows. */
const ACTIONS = ["success", "failure", "error", "pending", "unknown", "locked", "reset", "expired", "disabled", "revoked", "challenged", "denied"];
export const AUTH_MODEL = {
  version: "8.5.1",
  model: "Authentication",
  sha256: sha("d"),
  datasets: [
    {
      name: "All_Authentication",
      parent: null,
      constraint: "tag=authentication",
      tags: ["authentication"],
      own_tags: ["authentication"],
      fields: [
        { name: "action", type: "string", required: true, recommended: true, expected_values: ACTIONS, description: "The action performed on the resource.", inherited_from: null },
        { name: "app", type: "string", required: true, recommended: true, expected_values: [], description: IMG, inherited_from: null },
        { name: "src", type: "string", required: true, recommended: true, expected_values: [], description: "The source of the attempt.", inherited_from: null },
      ],
    },
    {
      name: "Failed_Authentication",
      parent: "All_Authentication",
      constraint: "action=failure",
      tags: ["authentication"],
      own_tags: [],
      fields: [
        { name: "reason", type: "string", required: false, recommended: false, expected_values: [], description: "Why it failed.", inherited_from: null },
        { name: "action", type: "string", required: false, recommended: true, expected_values: ACTIONS, description: "The action performed on the resource.", inherited_from: "All_Authentication" },
      ],
    },
  ],
};

function library() {
  return {
    packages: [
      { ...pkg("8.5.1", "c", 26, "avery", "2026-12-02T10:00:00+00:00"), status: "uploaded", installed_in: [LAB, ref("globex-prod")], modified_in: 1 },
      { ...pkg("6.3.0", "b", 22, "avery", "2026-12-01T10:00:00+00:00"), status: "uploaded", installed_in: [ref("globex-offline")], modified_in: 0 },
    ],
    missing: [{ version: "8.6.0", status: "missing", installed_in: [ref("initech-prod")] }],
  };
}

const counts = (o: Record<string, number> = {}) => ({ same: 0, modified: 0, env_only: 0, package_only: 0, unknown: 0, ...o });
const bundle = (version: string, source = "sandbox", keys = 3412) => ({
  version, sha256: sha("e"), source, uploaded_by: "avery", uploaded_at: "2026-12-03T10:00:00+00:00", keys,
  files: [{ file: "props.conf.spec", keys: 1200, deprecated: 3 }, { file: "transforms.conf.spec", keys: 400, deprecated: 0 }],
});
const LOCAL = [
  { model: "Authentication", result: "modified", differences: ["Dataset All_Authentication: field src_user_role added", "Field action: expected values add locked"], package_sha256: sha("d"), environment_sha256: sha("f") },
  { model: "Change", result: "unknown", differences: [], package_sha256: sha("1"), environment_sha256: null },
  ...MODEL_NAMES.filter((m) => m !== "Authentication" && m !== "Change").map((m) => ({ model: m, result: "same", differences: [], package_sha256: sha("2"), environment_sha256: sha("2") })),
];
const base = (environment: string, extra: Record<string, unknown>) => ({
  environment, kind: "production", connected: true, installed_version: "8.5.1", source: "rest", read_at: "2026-12-08T09:55:00+00:00", read_error: null,
  updated_by: "avery", updated_at: "2026-12-08T09:55:00+00:00", status: "match", block_reason: null, library_required: false, fallback: null,
  library: pkg("8.5.1", "c", 26, "avery", "2026-12-02T10:00:00+00:00"), use_modified: false,
  local_changes: { checked: false, reason: "not_read", read_at: null, counts: counts(), models: [] },
  sandbox: { id: "lab", cim_version: "8.5.1", same: true }, splunk_versions: [], ...extra,
});

export function envCims(): Record<string, Record<string, unknown>> {
  return {
    lab: base("lab", {
      kind: "sandbox", sandbox: undefined,
      local_changes: { checked: true, reason: null, read_at: "2026-12-08T09:55:00+00:00", counts: counts({ same: 26 }), models: MODEL_NAMES.map((m) => ({ model: m, result: "same", differences: [], package_sha256: sha("2"), environment_sha256: sha("2") })) },
      linked: [{ id: "globex-prod", name: "globex-prod", cim_version: "8.5.1", same: true }, { id: "initech-prod", name: "initech-prod", cim_version: "8.6.0", same: false }, { id: "globex-offline", name: "globex-offline", cim_version: "6.3.0", same: false }],
      splunk_versions: [{ version: "10.6.1", nodes: ["splunk.example.com"], spec_bundle: bundle("10.6.1") }],
    }),
    "globex-prod": base("globex-prod", {
      local_changes: { checked: true, reason: null, read_at: "2026-12-08T09:55:00+00:00", counts: counts({ same: 24, modified: 1, unknown: 1 }), models: LOCAL },
      splunk_versions: [{ version: "10.6.1", nodes: ["hf1.globex.example.com", "idx1.globex.example.com", "sh1.globex.example.com", "sh2.globex.example.com"], spec_bundle: bundle("10.6.1") }],
    }),
    "initech-prod": base("initech-prod", {
      installed_version: "8.6.0", status: "blocked", block_reason: "Upload Splunk_SA_CIM 8.6.0, the version installed in initech-prod", library_required: true, library: null,
      local_changes: { checked: false, reason: "no_library_package", read_at: "2026-12-08T09:55:00+00:00", counts: counts(), models: [] },
      sandbox: { id: "lab", cim_version: "8.5.1", same: false },
      splunk_versions: [{ version: "10.4.2", nodes: ["hf1.initech.example.com", "hf2.initech.example.com", "sh1.initech.example.com"], spec_bundle: null }],
    }),
    "globex-offline": base("globex-offline", {
      connected: false, installed_version: "6.3.0", source: "admin", read_at: null, updated_at: "2026-12-01T10:00:00+00:00",
      library: pkg("6.3.0", "b", 22, "avery", "2026-12-01T10:00:00+00:00"),
      local_changes: { checked: false, reason: "no_connection", read_at: null, counts: counts(), models: [] },
      sandbox: { id: "lab", cim_version: "8.5.1", same: false },
      splunk_versions: [{ version: "10.4.2", nodes: ["sh.offline.example.com"], spec_bundle: null }],
    }),
  };
}

/** The two production environments the spec adds to the Phase 17 fixture. */
export const CIM_ENVS = [
  ...ENVIRONMENTS,
  env("initech-prod", { customer_id: "initech", splunk_version: "10.4.2", cim_version: "8.6.0", node_count: 3 }),
  env("globex-offline", { connected: false, health: "offline", splunk_version: "10.4.2", cim_version: "6.3.0", node_count: 1 }),
];
export const CIM_DETAILS: Record<string, object> = {
  ...DETAILS,
  lab: { ...(DETAILS.lab as object), linked: ["globex-prod", "initech-prod", "globex-offline"] },
  "initech-prod": { ...CIM_ENVS[4], nodes: [node("40", "sh1.initech.example.com", ["search_head"], { splunk_version: "10.4.2" }), node("41", "hf1.initech.example.com", ["heavy_forwarder"], { splunk_version: "10.4.2" })], linked: [] },
  "globex-offline": { ...CIM_ENVS[5], nodes: [node("50", "sh.offline.example.com", ["standalone"], { management_url: null, last_check: null, last_checked_at: null, splunk_version: "10.4.2" })], linked: [] },
};

const refused = (status: number, message: string, reason: string, extra: Record<string, unknown> = {}) => ({
  status,
  json: { error: { code: status === 409 ? "conflict" : "invalid_request", message, request_id: "r-cim", reason, member: null, ...extra }, detail: message },
});
const fileName = (r: Route) => /filename="([^"]+)"/.exec(r.request().postDataBuffer()?.toString("latin1") ?? "")?.[1] ?? "";

export type CimMock = { library: ReturnType<typeof library>; cims: ReturnType<typeof envCims>; puts: Record<string, unknown>[]; installs: Record<string, unknown>[]; uploads: string[] };

/** Every Phase 17c read and write. Uploads answer by file name: traversal, link, old (5.3.0), cim-8.6.0;
 * specs-9.4.2, specs-10.6.1 (a mismatch from the 10.4.2 row), specs-10.4.2. */
export async function mockCim(page: Page, opts: { specsEmpty?: boolean; mountMissing?: boolean } = {}): Promise<CimMock> {
  const m: CimMock = { library: library(), cims: envCims(), puts: [], installs: [], uploads: [] };
  await page.route("**/api/engine/cim/library", (r) => {
    if (r.request().method() === "GET") return r.fulfill({ json: m.library });
    const name = fileName(r);
    m.uploads.push(name);
    if (name.includes("traversal")) return r.fulfill(refused(422, "unsafe member path '../../etc/cron.d/x'", "unsafe_path", { member: "../../etc/cron.d/x" }));
    if (name.includes("link")) return r.fulfill(refused(422, "link member 'Splunk_SA_CIM/default/evil'", "link_or_device", { member: "Splunk_SA_CIM/default/evil" }));
    if (name.includes("mismatch")) return r.fulfill(refused(422, "the package does not match the expected SHA-256", "checksum_mismatch"));
    if (name.includes("old")) return r.fulfill(refused(422, "Splunk_SA_CIM 5.3.0 is outside the supported range", "version_not_accepted"));
    const up = pkg("8.6.0", "a", 26, "avery", "2026-12-08T10:00:00+00:00");
    m.library = { packages: [{ ...up, status: "uploaded", installed_in: [ref("initech-prod")], modified_in: 0 }, ...m.library.packages], missing: [] };
    return r.fulfill({ status: 201, json: { ...up, created: true, expected_version: "8.6.0", matches_expected: true, unblocked: [ref("initech-prod")] } });
  });
  await page.route(/\/api\/engine\/cim\/library\/[0-9.]+$/, (r) => {
    const v = new URL(r.request().url()).pathname.split("/").pop()!;
    const p = m.library.packages.find((x) => x.version === v);
    if (!p) return r.fulfill(refused(404, `Splunk_SA_CIM ${v} isn't in the library.`, "not_found"));
    const data_models = MODEL_NAMES.slice(0, p.models).map((name) => ({ model: name, sha256: sha("2"), roots: [name === "Network_Traffic" ? "All_Traffic" : `All_${name}`], datasets: 3, fields: 12, required: 6, tags: name === "Web" ? ["web", IMG] : [name.toLowerCase()] }));
    return r.fulfill({ json: { ...p, data_models } });
  });
  await page.route(/\/api\/engine\/cim\/library\/[0-9.]+\/models\/\w+$/, (r) =>
    r.request().url().endsWith("/Authentication") ? r.fulfill({ json: AUTH_MODEL }) : r.fulfill(refused(404, "no data model", "not_found")),
  );
  await page.route(/\/api\/engine\/environments\/[a-z0-9_-]+\/cim(\/(refresh|install))?$/, (r) => {
    const parts = new URL(r.request().url()).pathname.split("/");
    const action = parts.at(-1) === "cim" ? "" : parts.at(-1)!;
    const id = parts[action ? parts.length - 3 : parts.length - 2]!;
    const c = m.cims[id];
    if (!c) return r.fulfill(refused(404, "no such environment", "not_found"));
    const method = r.request().method();
    if (method === "GET") return r.fulfill({ json: c });
    const body = JSON.parse(r.request().postData() || "{}");
    if (method === "PUT") {
      m.puts.push(body);
      m.cims[id] = { ...c, ...body };
      return r.fulfill({ json: m.cims[id] });
    }
    if (action === "refresh") return r.fulfill({ json: { read: { installed_version: c.installed_version, models: 26, read_error: null }, ...c } });
    m.installs.push({ environment: id, ...body });
    m.cims.lab!.installed_version = body.version;
    return r.fulfill({ json: { install: { installed_version: body.version, sha256: sha("b") }, ...m.cims.lab } });
  });
  await page.route("**/api/engine/specs", (r) => {
    if (r.request().method() === "GET")
      return r.fulfill({ json: opts.specsEmpty ? { bundles: [], missing: [] } : { bundles: [{ ...bundle("10.6.1"), used_by: [LAB, ref("globex-prod")] }], missing: [{ version: "10.4.2", status: "missing", used_by: [ref("globex-offline"), ref("initech-prod")] }] } });
    const name = fileName(r);
    m.uploads.push(name);
    if (name.includes("9.4.2")) return r.fulfill(refused(422, "Splunk Enterprise 9.4.2 is not supported", "unsupported_splunk_version"));
    const v = name.includes("10.6.1") ? "10.6.1" : "10.4.2";
    const raw = r.request().postDataBuffer()?.toString("latin1") ?? "";
    const expected = /name="expected_version"\r\n\r\n([0-9.]+)/.exec(raw)?.[1];
    if (expected && expected !== v && !/name="confirm_mismatch"\r\n\r\ntrue/.test(raw))
      return r.fulfill(refused(409, "The bundle is for another Splunk version.", "version_mismatch", { version: v, expected_version: expected }));
    return r.fulfill({ status: 201, json: { ...bundle(v, "upload", 3380), created: v === "10.4.2", used_by: v === "10.4.2" ? [ref("globex-offline"), ref("initech-prod")] : [], expected_version: "10.4.2", matches_expected: v === "10.4.2" } });
  });
  await page.route("**/api/engine/specs/collect", (r) =>
    opts.mountMissing
      ? r.fulfill(refused(409, "The engine can't read lab's Splunk files: the read-only mount isn't set up.", "mount_missing"))
      : r.fulfill({ json: { ...bundle("10.6.1"), created: false, used_by: [] } }),
  );
  return m;
}

// --- runs ---------------------------------------------------------------------------------------

const decisions = (cim_selection: unknown) => ({
  timestamp: { time_prefix: null, time_format: "%Y-%m-%dT%H:%M:%SZ", tz: null, confirmed_tz: null, first_raw: "2026-10-20T08:00:46Z", first_time: 1792483246 },
  values: [],
  ...(cim_selection === undefined ? {} : { cim_selection }),
});
const field = (cim_field: string, source_field: string | null, values: [string, number][], shape: string | null, required = true) => ({ cim_field, source_field, values: values.map(([value, count]) => ({ value, count })), shape, required });
export const SELECTION = {
  catalog: { source: "library", version: "8.5.1", environment: "lab" },
  warning: null,
  blocked: null,
  reason_cites_unseen: true,
  flagged: ["ips"],
  warnings: [],
  refused_first: null,
  reselected: { evidence: "CIM Intrusion_Detection: required fields 3/5 passed" },
  min_fit: 0.5,
  chosen: [["Network_Traffic", "All_Traffic"], ["Intrusion_Detection", "IDS_Attacks"]],
  cim_definitions: { Network_Traffic: sha("3"), Intrusion_Detection: sha("4") },
  categories: [
    {
      category: "traffic",
      models: [{
        model: "Network_Traffic", dataset: "All_Traffic", fit: 0.86, required_matched: 9, required_total: 10, reason: `Firewall flows with ports. ${SCRIPT}`,
        fields: [field("dest_port", "dstport", [["443", 210], ["53", 88], ["22", 9]], "port"), field("user", null, [], null), field("action", "act", [["deny", 120], ["allow", 300]], "enum")],
        enums: [{ cim_field: "action", source_values: ["deny", "drop"], cim_value: "blocked", events: 133 }],
        evidence: ["dstport: 96% coverage, shape port", "Tag network produced by category traffic"],
        definition_sha256: sha("3"), splunk: { passed: 14, in_source: 14, mapped: 14, not_in_source: [] },
      }],
      no_fit_reason: null,
      rejected: [{ model: "Web", reason: "No URL-shaped field; uri absent.", fit: 0.22 }, { model: "Network_Sessions", reason: "No session start or end.", fit: 0.35 }],
      unmapped: [{ model: "Network_Traffic", cim_field: "action", value: "reset", events: 12 }],
    },
    {
      category: "ips",
      models: [{
        model: "Intrusion_Detection", dataset: "IDS_Attacks", fit: 0.41, required_matched: 4, required_total: 7, reason: "signature field in the payload.", fields: [field("signature", "sig", [["ET SCAN", 40]], "text")], enums: [],
        evidence: ["sig: 40% coverage"], definition_sha256: sha("4"), splunk: null,
      }],
      no_fit_reason: null, rejected: [], unmapped: [],
    },
    { category: "heartbeat", models: [], no_fit_reason: "Keep-alive messages carry no security fields.", rejected: [{ model: "Performance", reason: "No metric values.", fit: 0.12 }], unmapped: [] },
  ],
};

const report = (selection: unknown, key_check: unknown) => {
  const r = run("awaiting_approval").record.report;
  return { ...r, decisions: decisions(selection), key_check };
};
const withReport = (job: string, status: string, rep: object, extra: Record<string, unknown> = {}) => {
  const b = run(status);
  return { ...b, job, record: { ...b.record, report: rep }, ...extra };
};

export const RUNS: Record<string, object> = {
  "3f9a21c0": withReport("3f9a21c0", "awaiting_approval", report(SELECTION, { checked: true, skipped: false, splunk_version: "10.6.1", unknown: [], deprecated: ["SHOULD_LINEMERGE"] }), { cim_version: "8.5.1" }),
  a41c9e55: withReport("a41c9e55", "done", report({ ...SELECTION, catalog: { source: "bundled", version: null, environment: "lab" }, warning: "no library package for CIM 8.5.1 on lab. Upload it to use every data model.", reason_cites_unseen: false, reselected: null }, { checked: false, skipped: true, splunk_version: "10.6.1", unknown: [], deprecated: [] })),
  "0c7731be": withReport("0c7731be", "done", report(undefined, undefined)),
  "5b7e0d14": {
    ...run("profile_review"), job: "5b7e0d14",
    format_hint: { format: "cef", payload_format: null, encoding: "utf-8", header_lines: 0, confidence: 0.92, evidence: ['40 of 40 lines start with "CEF:0|"', "first line: <b>x</b> CEF:0|Acme|FW|7.2|100|allow|3|src=192.0.2.10"] },
    format_disagreement: "Code detected CEF; the Profiler says key=value.",
  },
  // CSV with one header line, no format hint (header lines as a correction).
  c5v0aa01: { ...run("profile_review"), job: "c5v0aa01", profile: { ...run("profile_review").profile, format: "csv", header_lines: 1 } },
  "8d02aa71": {
    ...run("profile_review"), job: "8d02aa71",
    profile: { ...run("profile_review").profile, format: "syslog_payload", payload_format: "cef", encoding: "utf-16le", header_lines: 0, time_source: "payload" },
    format_hint: { format: "syslog_payload", payload_format: "cef", encoding: "utf-16le", header_lines: 0, confidence: 0.95, evidence: ["byte order mark FF FE", "syslog header then CEF:0|"] },
    format_disagreement: null,
  },
};

/** One synthetic run at its own id, with the shared ledger (up to the profile review for review runs). */
export async function mockCimRun(page: Page, job: string, run: object = RUNS[job]!) {
  const body = run as { status: string };
  const stream = body.status === "profile_review" ? LEDGER.slice(0, 3) : LEDGER;
  await page.route(`**/api/engine/runs/${job}/masked-regression`, (r) => r.fulfill({ status: 404, json: { detail: "not found" } }));
  await page.route(`**/api/engine/runs/${job}`, (r) => (r.request().method() === "GET" ? r.fulfill({ json: body }) : r.fallback()));
  await page.route(`**/api/engine/runs/${job}/stream`, (r) => r.fulfill({ status: 200, contentType: "text/event-stream", body: sse(stream) }));
}
