// Phase 17c: the CIM library, spec bundles, an environment's CIM state and the format check
// (engine api/cim_api.py, api/app.py). Every string from these shapes renders as text.

import { ApiError } from "@/lib/api";

export type EnvRef = { id: string; name: string; kind: "sandbox" | "production" };
export type CimPackage = { version: string; sha256: string; size: number; models: number; uploaded_by: string; uploaded_at: string | null; status: "uploaded"; installed_in: EnvRef[]; modified_in: number };
export type CimMissing = { version: string; status: "missing"; installed_in: EnvRef[] };
export type CimLibrary = { packages: CimPackage[]; missing: CimMissing[] };
export type CimModelRow = { model: string; sha256: string; roots: string[]; datasets: number; fields: number; required: number; tags: string[] };
export type CimVersionView = Omit<CimPackage, "status"> & { data_models: CimModelRow[] };
export type CimField = { name: string; type: string; required: boolean; recommended: boolean; expected_values: string[]; description: string; inherited_from: string | null };
export type CimDataset = { name: string; parent: string | null; constraint: string; tags: string[]; own_tags: string[]; fields: CimField[] };
export type CimModelView = { version: string; model: string; sha256: string; datasets: CimDataset[] };
export type CimUploadResult = Omit<CimPackage, "status" | "installed_in" | "modified_in"> & { created: boolean; expected_version: string | null; matches_expected: boolean | null; unblocked: EnvRef[] };

export type ModelResult = "same" | "modified" | "env_only" | "package_only" | "unknown";
export type LocalModel = { model: string; result: ModelResult; differences: string[]; package_sha256: string | null; environment_sha256: string | null };
export type SpecFile = { file: string; keys: number; deprecated: number };
export type SpecBundle = { version: string; sha256: string; source: "sandbox" | "upload"; uploaded_by: string; uploaded_at: string; keys: number; files: SpecFile[] };
export type EnvCim = {
  environment: string;
  kind: "sandbox" | "production";
  connected: boolean;
  installed_version: string | null;
  source: "rest" | "admin" | null;
  read_at: string | null;
  read_error: string | null;
  updated_by: string | null;
  updated_at: string | null;
  status: "match" | "blocked" | "not_installed" | "unknown";
  block_reason: string | null;
  library_required: boolean;
  fallback: { catalog: "bundled"; models: number } | null;
  library: Omit<CimPackage, "status" | "installed_in" | "modified_in"> | null;
  use_modified: boolean;
  local_changes: { checked: boolean; reason: "no_connection" | "no_library_package" | "not_read" | null; read_at: string | null; counts: Record<ModelResult, number>; models: LocalModel[] };
  sandbox?: { id: string; cim_version: string | null; same: boolean };
  linked?: { id: string; name: string; cim_version: string | null; same: boolean }[];
  splunk_versions: { version: string; nodes: string[]; spec_bundle: SpecBundle | null }[];
};
export type SpecList = { bundles: (SpecBundle & { used_by: EnvRef[] })[]; missing: { version: string; status: "missing"; used_by: EnvRef[] }[] };

export const SPLUNKBASE_CIM = "https://splunkbase.splunk.com/app/1621";
export const SPEC_COMMAND = "tar czf specs.tgz -C $SPLUNK_HOME/etc system/README system/default/props.conf splunk.version";
export const CIM_VERSION = /^\d+\.\d+\.\d+$/;

/** Problems that mark the "CIM and versions" tab (screens-cim.md "Other environment tabs touched"). */
export function cimProblems(c: EnvCim): number {
  const modified = c.local_changes.models.some((m) => m.result === "modified") && !c.use_modified;
  return (c.status === "blocked" || c.status === "not_installed" ? 1 : 0) + (modified ? 1 : 0) + c.splunk_versions.filter((v) => !v.spec_bundle).length;
}

// copy.md "Log formats".
const FORMAT_WORD: Record<string, string> = {
  json: "JSON, one object per line",
  json_multiline: "JSON, multi-line",
  kv: "key=value",
  syslog: "Syslog",
  cef: "CEF",
  leef: "LEEF",
  csv: "CSV",
  delimited: "Delimited (tab or pipe)",
  w3c: "W3C (IIS)",
  xml: "XML",
  multiline_text: "Multi-line text",
  fixed_width: "Fixed-width",
  other: "Other",
};
export function formatWord(format: string, payload?: string | null): string {
  if (format === "syslog_payload") return `Syslog with a ${payload ? (FORMAT_WORD[payload] ?? payload) : "structured"} payload`;
  return FORMAT_WORD[format] ?? format;
}
export function encodingWord(enc: string | null | undefined): string {
  const e = (enc ?? "utf-8").toLowerCase().replace(/_/g, "-");
  if (e === "utf-16le" || e === "utf-16-le") return "UTF-16LE (byte order mark found)";
  if (e === "utf-16be" || e === "utf-16-be") return "UTF-16BE (byte order mark found)";
  if (e === "latin-1" || e === "iso-8859-1" || e === "latin1") return "Latin-1";
  if (e === "windows-1252" || e === "cp1252") return "Windows-1252";
  return "UTF-8";
}

const cut = (s: string) => (s.length > 120 ? `${s.slice(0, 120)}…` : s);
const AGAIN = "Splunkbase packages contain none. Download the package again.";
const CHECK = "Check that this is Splunk_SA_CIM, not a bundle of apps.";
const SPEC_CMD = "Create the bundle with the command shown.";

/** The refusal's second and third lines (screens-cim.md "Refusal messages") from the engine's
 * stable reason code; unknown codes show the engine's own message as text. */
export function refusal(e: unknown, kind: "cim" | "spec"): { why: string; fix: string } {
  if (!(e instanceof ApiError)) return { why: e instanceof Error ? e.message : String(e), fix: "Try again in a moment." };
  const member = e.member ? cut(e.member) : "a file";
  const version = /\d+(\.\d+){1,3}/.exec(e.message)?.[0] ?? "";
  const spec = kind === "spec";
  switch (e.reason) {
    case "not_gzip_tar":
      return { why: "The file isn't a .tgz or .spl archive.", fix: spec ? SPEC_CMD : "Upload the package file from Splunkbase unchanged." };
    case "link_or_device":
      return { why: `It contains a link or device file: ${member}.`, fix: spec ? SPEC_CMD : AGAIN };
    case "unsafe_path":
      return { why: `A file path points outside the package: ${member}.`, fix: spec ? SPEC_CMD : AGAIN };
    case "too_many_members":
      return { why: "It has more than 2,000 files.", fix: spec ? SPEC_CMD : CHECK };
    case "member_too_large":
      return { why: `${member} is larger than 8 MB.`, fix: spec ? SPEC_CMD : CHECK };
    case "total_too_large":
      return { why: "It unpacks to more than 64 MB.", fix: spec ? SPEC_CMD : CHECK };
    case "model_too_deep":
      return { why: `The data model file ${member} is nested more than 64 levels deep.`, fix: "Download the package again; a real data model file is never this deep." };
    case "too_many_models":
      return { why: "It holds more than 200 data models.", fix: CHECK };
    case "no_models":
      return { why: "It holds no data model files.", fix: "Upload the Splunk_SA_CIM package itself, not another add-on." };
    case "no_version":
      return { why: "No version found in default/app.conf.", fix: "Upload the Splunk_SA_CIM package itself, not another add-on." };
    case "version_not_accepted":
      return { why: `Splunk_SA_CIM ${version || "this version"} is outside the accepted range: 6.3.0 or later and below 9.0.0.`, fix: "Splunk Enterprise 10.2 to 10.6 need 6.3.0 or later. Upload a version in the range." };
    case "version_conflict":
      return {
        why: spec
          ? `The spec bundle for Splunk ${version} is already stored with a different SHA-256${e.sha256 ? ` (${e.sha256.slice(0, 12)}…)` : ""}.`
          : `Splunk_SA_CIM ${version} is already in the library with a different SHA-256${e.sha256 ? ` (${e.sha256.slice(0, 12)}…)` : ""}.`,
        fix: "Uploads are kept for good and never replaced. Check where this file came from.",
      };
    case "checksum_mismatch":
      return { why: "Its SHA-256 doesn't match the Splunkbase checksum you entered.", fix: "Download the package from Splunkbase again, or check the checksum you copied." };
    case "no_splunk_version":
      return { why: "No splunk.version file found.", fix: "Create the bundle with the command shown, from $SPLUNK_HOME/etc." };
    case "unsupported_splunk_version":
      return { why: `Splunk Enterprise ${version || "of this bundle"} is not supported.`, fix: "Parsemaxxing supports 10.2 and later (D10)." };
    case "spec_too_large":
      return { why: `${member} is too large to be a spec file.`, fix: SPEC_CMD };
    case "no_spec_files":
      return { why: "It holds no .spec files.", fix: SPEC_CMD };
    default:
      return { why: e.message, fix: e.status === 413 ? "The file is larger than 64 MB." : "Check the file, then try again." };
  }
}
