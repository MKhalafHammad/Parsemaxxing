import { ApiError, CSRF_HEADER, type ConfChange } from "@/lib/api";
import { absoluteTime } from "@/lib/utils";

// Add-on versions (engine api/addons_api.py, Phase 17b; docs/ux/screens-addons.md). Display only:
// the engine verifies every hash and decides every action.

export type Integrity = "ok" | "failed" | "missing" | "unchecked";
export type AddonSummary = {
  app: string;
  sourcetype: string;
  vendor: string;
  product: string;
  current_version: string | null;
  latest_version: string | null;
  versions: string[];
  legacy_name: boolean;
  integrity?: "ok" | "attention";
  deprecated_count?: number;
  updated_at: string | null;
};
export type Changelog = { summary?: string; patched?: string[]; changed_keys?: string[]; changes?: ConfChange[]; truncated?: boolean } | null;
export type AddonVersion = {
  version: string;
  parent_version: string | null;
  job_id: string;
  sha256: string;
  test_sha256: string | null;
  approved_by: string | null;
  created_at: string;
  current: boolean;
  deprecated: { reason: string; by: string; at: string } | null;
  integrity: Integrity;
  regression: "ready" | "not_stored" | "none";
  regression_reason?: string | null;
  changelog: Changelog;
};
export type AddonEvent = { id: number; at: string; event: string; data: Record<string, unknown> };
export type Versions = { versions: AddonVersion[]; events: AddonEvent[] };
export type FileEntry = { path: string; size: number; sha256: string };
export type VersionDetail = AddonVersion & { files: FileEntry[]; packages?: { kind: string; sha256: string; size: number }[] };
export type FileView = { path: string; size: number; sha256: string; text: string | null; binary: boolean; kind: "conf" | "csv" | "text"; rows?: string[][] };
export type ConfDiffRow = { stanza: string; key: string | null; status: "added" | "removed" | "changed"; from: string | null; to: string | null };
export type TextRow = { op: "same" | "add" | "remove" | "change"; from_no: number | null; to_no: number | null; from: string | null; to: string | null };
export type CompareResult = {
  from: string;
  to: string;
  files: { path: string; status: "added" | "removed" | "changed" | "same"; truncated?: boolean }[];
  confs: Record<string, ConfDiffRow[]>;
  text: Record<string, TextRow[]>;
  /** The engine's row cap was hit: some files carry `truncated` and no text rows. */
  truncated?: boolean;
};
export type MigrationReport = { counts: Record<string, number>; versions: { app: string; version: string; result: string; at: string | null }[]; last_run: string | null };

// The engine's own patterns (api/addons_api.py APP_RE, VERSION_RE): checked before any request.
export const APP_RE = /^TA-(parsemaxxing|parsewright)-[a-z0-9_:-]{1,100}$/;
export const VERSION_RE = /^\d{1,6}\.\d{1,6}\.\d{1,6}$/;
export const FILE_VIEW_LIMIT = 1024 * 1024; // the engine's per-file cap
export const LINE_LIMIT = 2000;

export const semver = (v: string) => v.split(".").map(Number);
export function cmpVersion(a: string, b: string): number {
  const x = semver(a);
  const y = semver(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) if ((x[i] ?? 0) !== (y[i] ?? 0)) return (x[i] ?? 0) - (y[i] ?? 0);
  return 0;
}
export const newestFirst = (vs: AddonVersion[]) => [...vs].sort((a, b) => cmpVersion(b.version, a.version));

/** A route segment decoded; a malformed `%` keeps the raw text, which no app or version pattern
 * accepts, so the page shows its not-found state instead of throwing. */
export function segment(raw: string): string {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

export const addonHref = (app: string) => `/addons/${encodeURIComponent(app)}`;
export const versionHref = (app: string, v: string) => `${addonHref(app)}/versions/${encodeURIComponent(v)}`;
export const compareHref = (app: string, from?: string | null, to?: string | null) => {
  const q = new URLSearchParams();
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  const s = q.toString();
  return `${addonHref(app)}/compare${s ? `?${s}` : ""}`;
};
/** The engine path of a listed file: each segment encoded, never a joined caller path. */
export const fileApi = (app: string, v: string, path: string) => `/addons/${app}/versions/${v}/files/${path.split("/").map(encodeURIComponent).join("/")}`;

/** The badges of a version, worst first (screens-addons.md "Status words on these screens"). */
export type Tone = "good" | "info" | "warn" | "bad" | "neutral";
export function badges(v: AddonVersion, latest: string | null, failed = false): { word: string; tone: Tone }[] {
  const out: { word: string; tone: Tone }[] = [];
  if (failed || v.integrity === "failed") out.push({ word: "Integrity failed", tone: "bad" });
  else if (v.integrity === "missing") out.push({ word: "Package missing", tone: "bad" });
  if (v.current) out.push({ word: "Runs on lab", tone: "good" });
  if (v.version === latest) out.push({ word: "Latest", tone: "info" });
  if (v.deprecated) out.push({ word: "Deprecated", tone: "warn" });
  if (v.regression !== "ready") out.push({ word: "No regression set", tone: "warn" });
  return out;
}
/** "Integrity failed" or "Package missing" when the version's package can't be read, else "". */
export const brokenWord = (v: AddonVersion, failed = false) => (failed || v.integrity === "failed" ? "Integrity failed" : v.integrity === "missing" ? "Package missing" : "");

export const isIntegrityError = (e: unknown) => e instanceof ApiError && e.status === 409 && e.message === "integrity failed";
export const isMissingError = (e: unknown) => e instanceof ApiError && e.status === 409 && e.message === "package missing";

/** "2026-11-30", in the user's zone. */
export const day = (s: string) => absoluteTime(new Date(s)).slice(0, 10);
export const short = (sha: string) => `${sha.slice(0, 4)}…${sha.slice(-4)}`;
export function size(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
export const plural = (n: number, w: string, ws = `${w}s`) => `${n} ${n === 1 ? w : ws}`;
export const lines = (text: string) => text.replace(/\n$/, "").split("\n");

/** When and how the current version got onto lab: its latest revert, rollback, update or registration. */
export function since(events: AddonEvent[], current: string | null): { at: string; how: string } | null {
  if (!current) return null;
  const e = events.find(
    (x) => (["reverted", "rolled_back", "updated"].includes(x.event) && x.data.to === current) || (x.event === "registered" && x.data.version === current),
  );
  if (!e) return null;
  const by = typeof e.data.by === "string" ? ` by ${e.data.by}` : "";
  const how = e.event === "reverted" ? (cmpVersion(current, String(e.data.from ?? current)) < 0 ? `reverted${by}` : `rolled forward${by}`) : e.event === "rolled_back" ? "rolled back (v1 command)" : "registered";
  return { at: e.at, how };
}

/** Lineage as a parent chain from the root, and the versions that patch this one. */
export function lineage(versions: AddonVersion[], v: string): { chain: string[]; children: string[] } {
  const parent = new Map(versions.map((x) => [x.version, x.parent_version]));
  const chain = [v];
  for (let at = parent.get(v); at && !chain.includes(at) && chain.length < 1000; at = parent.get(at)) chain.unshift(at);
  return { chain, children: versions.filter((x) => x.parent_version === v).map((x) => x.version).sort(cmpVersion) };
}

/** Download through the proxy, under the engine's file name. With `expected`, the received bytes
 * are hashed here and a mismatch is refused as "integrity failed" before anything is saved
 * (appsec P17b-L9: the header alone proves nothing). */
export async function download(path: string, fallbackName: string, expected?: string | null): Promise<void> {
  const res = await fetch(`/api/engine${path}`, { headers: { [CSRF_HEADER]: "1" }, cache: "no-store" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const err = body?.error;
    const message = err ? err.message : body?.detail;
    throw new ApiError(typeof message === "string" ? message : `request failed (${res.status})`, res.status, err?.code ?? "", err?.request_id ?? res.headers.get("x-request-id") ?? "");
  }
  const name = /filename="([A-Za-z0-9._:-]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? fallbackName;
  const buf = await res.arrayBuffer();
  if (expected && (await sha256Hex(buf)) !== expected) throw new ApiError("integrity failed", 409, "hash_mismatch", res.headers.get("x-request-id") ?? "");
  // octet-stream: the browser keeps the engine's name (no ".txt" added to SHA256SUMS).
  const url = URL.createObjectURL(new Blob([buf], { type: "application/octet-stream" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export async function sha256Hex(buf: ArrayBuffer): Promise<string> {
  const d = new Uint8Array(await crypto.subtle.digest("SHA-256", buf));
  return Array.from(d, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** After an action, focus returns to the page's h1 (screens-addons.md). */
export function focusH1(tries = 60) {
  // Once no dialog is open (its close hands focus back to the trigger), then one more frame.
  requestAnimationFrame(() => {
    if (document.querySelector("dialog[open]") && tries > 0) return focusH1(tries - 1);
    requestAnimationFrame(() => {
      const h1 = document.querySelector<HTMLElement>("main h1");
      if (!h1) return;
      h1.tabIndex = -1;
      h1.focus();
    });
  });
}
