import { loginUrl } from "@/lib/next-path";

// Client-side calls go only to this app's own /api/engine proxy. Every call carries the
// custom header the proxy and the engine require for state changes (CSRF, threat T8.3).
export const CSRF_HEADER = "X-Parsemaxxing";

export type Role = "viewer" | "admin";
export type User = {
  id: string;
  username: string;
  display_name: string;
  role: Role;
  source: string;
  mfa: boolean;
  disabled: boolean;
  last_login_at: string | null;
  created_at: string;
  locked?: boolean; // GET /auth/users only
};
export type Stage = "mfa" | "enrol" | "full";
export type SessionTimes = { idle_expires_at?: string | null; absolute_expires_at?: string | null };
export type Me = { user: User; stage: Stage; via: string; mfa_required?: boolean } & SessionTimes;
export type SignedIn = { stage: Stage; user: User; recovery_codes_left?: number };
export type Session = { id: string; created_at: string; last_seen_at: string; expires_at: string; ip: string; user_agent: string; current: boolean };
export type ApiToken = { id: string; name: string; role: Role; owner: string; created_at: string; expires_at: string; last_used_at: string | null; status: "active" | "expired" | "revoked" };
// Directory sign-in settings (GET/PUT /auth/ldap, admin). Secrets never appear: the bind
// password is only `bind_password_set`, the CA bundle only its certificate summary.
export type LdapServer = { url: string; start_tls: boolean };
export type GroupMode = "member_of" | "member" | "ad_nested";
export type LdapSettings = {
  enabled: boolean;
  servers: LdapServer[];
  bind_dn: string | null;
  user_search_base: string | null;
  user_filter: string;
  username_attribute: string;
  display_name_attribute: string;
  group_mode: GroupMode;
  group_search_base: string | null;
  nested_groups: boolean;
  group_roles: Record<string, Role>;
  connect_timeout_seconds: number;
  read_timeout_seconds: number;
  page_size: number;
  require_mfa: boolean;
  session_max_hours: number;
};
export type Certificate = { subject: string; issuer: string; not_after: string; sha256: string };
export type LdapView = {
  settings: LdapSettings;
  bind_password_set: boolean;
  ca_bundle: Certificate[] | null;
  sources: Record<string, string>;
  version: number;
  missing_for_enable: string[];
  local_admins: string[];
};
export type LdapStep = { step: string; ok: boolean; detail: string; certificate_info?: Certificate };
export type LdapConnection = { ok: boolean; servers: { url: string; ok: boolean; steps: LdapStep[] }[] };
export type LdapLookup = { ok: boolean; found: number; dn: string | null; matched_groups: string[]; role: Role | null; message: string };
export type AuditEvent = { id: number; at: string; actor: string; user_id: string | null; event: string; outcome: string; ip: string; detail: Record<string, unknown> };

// Phase 15 app shell (engine api/shell.py, api/settings_api.py).
export type SetupItem = { id: string; done: boolean; blocked: boolean; optional: boolean; planned: boolean; reason: string; unknown?: boolean; [k: string]: unknown };
export type SetupStatus = { complete: boolean; items: SetupItem[] };
export type NeedsYouItem = {
  kind: "profile_review" | "awaiting_approval" | "run_failed" | "token_expiring" | "setup_incomplete" | string;
  actionable: boolean;
  job?: string;
  status?: string;
  file_name?: string | null;
  at?: string | null;
  token_id?: string;
  name?: string;
  expires_at?: string;
  days_left?: number;
  open?: string[];
};
export type NeedsYou = { items: NeedsYouItem[]; count: number };
export type SearchResult =
  | { kind: "run"; job: string; status: string; file_name: string | null; sourcetype: string | null; at: string | null }
  | { kind: "addon"; app: string; sourcetype: string | null; version: string | null };
export type SearchResults = { results: SearchResult[]; truncated: boolean };
export type HealthCheck = { id: string; status: "ok" | "warn" | "fail" | "unknown"; detail: string; fix: string; checked_at?: string | null; [k: string]: unknown };
export type SecurityHealth = { status: HealthCheck["status"]; checks: HealthCheck[] };
export type About = { version: string; commit: string | null; migrations: { applied: string[]; pending: string[] }; licence: string; third_party_notices: string; splunk_supported: string };
export type JsonSchema = { type?: string | string[]; enum?: unknown[]; anyOf?: JsonSchema[]; minimum?: number; maximum?: number; exclusiveMinimum?: number; exclusiveMaximum?: number; minLength?: number; maxLength?: number; format?: string; $ref?: string; title?: string; description?: string; items?: JsonSchema; const?: unknown };
export type SettingSchema = { name: string; secret: boolean; scopes: string[]; env: string | null; default: unknown; schema: JsonSchema };
export type SettingsGroupSchema = { group: string; version: number; fields: SettingSchema[]; defs?: Record<string, JsonSchema>; route?: string };
export type SecretValue = { set: boolean; updated_at: string | null };
export type SettingSource = "default" | "platform" | "environment" | "client" | "environment variable";
export type SettingField = { source: SettingSource; read_only: boolean; secret: boolean; set_here: boolean; settable_here: boolean; value: unknown };
export type SettingsView = { group: string; scope: { environment: string; client: string; level: string }; version: number; fields: Record<string, SettingField> };
export type SettingsChange = { group: string; field: string; old: unknown; new: unknown };
export type HistoryRow = { id: number; at: string; actor: string; environment: string; client: string; group: string; field: string; action: string; old: unknown; new: unknown; redacted: boolean };
// Phase 16 provider registry and per-agent models (engine api: /llm/*). The API key is never
// returned: only `api_key_set` and when it was last changed.
export type LlmKind = "openai_compatible" | "azure_openai" | "anthropic";
export type Hosting = "hosted" | "on_prem";
export type ProbeResult = { ok: boolean; mode: string | null; tries: { mode: string; ok: boolean; error: string | null }[]; latency_ms: number; usage: { input_tokens: number; output_tokens: number; cost_usd: number } };
export type LlmPreset = { name: string; kind: LlmKind; base_url: string; hosting: Hosting };
export type ProviderFields = {
  id: string;
  name: string;
  kind: LlmKind;
  preset: string | null;
  base_url: string;
  model: string;
  azure_deployment: string | null;
  azure_api_version: string | null;
  hosting: Hosting;
  timeout_s: number;
  concurrency: number;
  context_window: number | null;
  max_output_tokens: number | null;
  price_in_per_mtok: number;
  price_out_per_mtok: number;
};
export type LlmProvider = ProviderFields & { api_key_set: boolean; api_key_updated_at: string | null; probe: ProbeResult | null; used_by: string[]; source: "registry" | "v1"; version: number; updated_at: string | null; problem?: string | null };
export type BlockedBy = { environment: string; client: string; provider: string };
export type AgentAssignment = { agent: string; primary: string | null; fallback: string | null; version: number; built: boolean; blocked_by: BlockedBy[] };
export type LlmUsage = { tokens_today: number; cost_today_usd: number; daily_token_budget: number; daily_cost_cap_usd: number; run_token_ceiling: number; run_cost_cap_usd: number; kill_switch: boolean; budget_hits_7d: number };
export type TestResult = { ok: boolean; reason: string | null; message: string; latency_ms: number; tokens?: number | null; model?: string };
export type SplunkTest = { ok: boolean; tokens: Record<"search" | "deploy", TestResult>; version: string | null; version_supported: boolean | null; cim_installed: boolean | null; tls_verify: boolean; host: string; port: number };

export type Job = {
  job: string;
  status: string;
  source_key: string;
  form: Record<string, unknown>;
  tokens: number;
  created_at: string;
  updated_at: string;
};

export type Highlight = { start: number; end: number; field: string };
export type ReportEvent = { time: number; raw: string; fields: Record<string, string>; highlights: Highlight[] };
export type Score = { model: string; passed: number; mapped: number; in_source: number; not_in_source: string[]; line: string };
export type UpdateReview = {
  app: string;
  version_from: string;
  version_to: string;
  patched: string[];
  diff: Record<string, string>;
  changes?: ConfChange[]; // structured rows (newer runs); the unified diff is never shown
  changed_keys?: string[];
  overrides: string[];
  notes: string[];
  old_event: ReportEvent | null;
  rollback: string;
};
export type ConfChange = {
  file: string;
  stanza: string;
  key: string;
  before: string | null;
  after: string | null;
  change: "added" | "removed" | "changed" | "unchanged";
};
export type Decisions = {
  timestamp: {
    time_prefix: string | null;
    time_format: string;
    tz: string | null;
    confirmed_tz: string | null;
    first_raw: string;
    first_time: number;
  };
  values: { cim_field: string; from: string; pairs: { from: string; to: string; count: number }[]; identity?: boolean; distinct?: number; unavailable?: string }[];
  cim_selection?: CimSelection | null;
};
// Phase 17c data model selection (orchestrator/run.py selection_record), every string agent or log text.
export type FieldPlan = { cim_field: string; source_field: string | null; values: { value: string; count: number | null }[]; shape: string | null; required: boolean };
export type ChosenModel = {
  model: string;
  dataset: string;
  fit: number;
  required_matched: number;
  required_total: number;
  reason: string;
  fields: FieldPlan[];
  enums: { cim_field: string; source_values: string[]; cim_value: string; events: number }[];
  evidence: string[];
  definition_sha256: string | null;
  splunk: { passed: number; in_source: number; mapped: number; not_in_source: string[] } | null;
};
export type CategoryChoice = {
  category: string;
  models: ChosenModel[];
  no_fit_reason: string | null;
  rejected: { model: string; reason: string; fit: number | null }[];
  unmapped: { model: string; cim_field: string; value: string; events: number }[];
};
export type CimSelection = {
  catalog: { source: "library" | "bundled" | "modified" | null; version: string | null; environment: string | null };
  warning: string | null;
  blocked: string | null;
  categories: CategoryChoice[];
  chosen?: [string, string][];
  reason_cites_unseen?: boolean;
  flagged?: string[];
  warnings?: string[];
  refused_first?: unknown;
  reselected?: { evidence: string } | null;
  min_fit?: number;
  cim_definitions?: Record<string, string>;
};
export type KeyCheck = { checked: boolean; skipped: boolean; splunk_version: string | null; unknown: string[]; deprecated: string[] };
export type FormatHint = { format: string; payload_format: string | null; encoding: string; header_lines: number; confidence: number; evidence: string[] };
export type Report = {
  events: ReportEvent[];
  mapping: { cim_field: string; kind: string; from: string; example: string }[];
  scores: Score[];
  confs: Record<string, string>;
  holdout: { learned_from: number; validated_on: number };
  update?: UpdateReview;
  /** "manifest": checked against a known answer (generator samples); "mechanical": any other log. */
  validation?: "manifest" | "mechanical";
  decisions?: Decisions;
  key_check?: KeyCheck;
};
export type TA = { app: string; sourcetype: string; current_version: string; versions: string[] };
export type Profile = {
  format: string;
  vendor: string;
  product: string;
  sourcetype: string;
  timestamp_example: string;
  timezone_in_timestamp: boolean;
  timezone_hint: string | null;
  event_categories: string[];
  fields: { name: string; coverage: number }[];
  cim_targets: string[];
  payload_format?: string | null;
  encoding?: string;
  header_lines?: number;
  time_source?: "header" | "payload";
};
export type RunDetail = Job & {
  needs_timezone?: boolean;
  format_hint?: FormatHint | null;
  format_disagreement?: string | null;
  cim_version?: string | null;
  cim_definitions?: Record<string, string> | null;
  profile: Profile | null;
  stage_index: number | null;
  record: {
    app?: string;
    test_app?: string;
    sourcetype?: string;
    sha256_test?: string;
    approved_sha256?: string;
    sha256_promoted?: string;
    smoke?: string;
    report?: Report;
    kind?: string;
    update_of?: string;
    version_from?: string;
    version_to?: string;
    result?: string;
  };
};
export type LedgerEvent = { id: number; at: string; event: string; data: Record<string, unknown> };

/** An engine or proxy error: the envelope's message, plus the request id that finds it in the logs. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
    readonly requestId: string,
    /** Seconds, from Retry-After on a 429 (rate limit). */
    readonly retryAfter: number | null = null,
    /** Stable refusal fields some routes add to the envelope (Phase 17c uploads: reason, member, sha256). */
    readonly extra: { reason?: string; member?: string | null; sha256?: string; version?: string } = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
  get reason() {
    return typeof this.extra.reason === "string" ? this.extra.reason : "";
  }
  get member() {
    return typeof this.extra.member === "string" ? this.extra.member : "";
  }
  get version() {
    return typeof this.extra.version === "string" ? this.extra.version : "";
  }
  get sha256() {
    return typeof this.extra.sha256 === "string" ? this.extra.sha256 : "";
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`/api/engine${path}`, {
    ...init,
    headers: { ...(init.headers ?? {}), [CSRF_HEADER]: "1" },
    cache: "no-store",
  });
  const body = await res.json().catch(() => ({}));
  // A session that ended mid-use: back to sign-in, returning here afterwards. Sign-in and
  // setup answer 401 for a wrong password or code, which their own pages show.
  if (res.status === 401 && typeof window !== "undefined" && !/^\/(auth\/(login|me)|setup)/.test(path)) {
    window.location.assign(loginUrl(window.location.pathname + window.location.search, true));
  }
  if (!res.ok) {
    // Envelope: {"error": {code, message, request_id}, "detail": message}; `detail` alone is v1.
    const err = body?.error;
    const message = err ? err.message : body?.detail;
    throw new ApiError(
      typeof message === "string" ? message : `request failed (${res.status})`,
      res.status,
      typeof err?.code === "string" ? err.code : "",
      typeof err?.request_id === "string" ? err.request_id : (res.headers.get("x-request-id") ?? ""),
      res.status === 429 && /^\d{1,6}$/.test(res.headers.get("retry-after") ?? "") ? Number(res.headers.get("retry-after")) : null,
      err && typeof err === "object" ? { reason: err.reason, member: err.member, sha256: err.sha256, version: err.version } : {},
    );
  }
  return body as T;
}

/** Polling and other background reads: the engine does not count them as activity, so the
 * idle timeout (and its warning banner) reflects what the person did, not what the page did. */
export const BACKGROUND: RequestInit = { headers: { "X-Pmx-Background": "1" } };

export const postJson = <T,>(path: string, data: unknown, method = "POST") =>
  api<T>(path, { method, body: JSON.stringify(data), headers: { "Content-Type": "application/json" } });

// Phase 17 customers, environments and nodes (engine api/environments_api.py). Credentials are
// never returned: only whether each is set, when it changed and when it expires.
export type Health = "ok" | "warning" | "failing" | "untested" | "offline";
export type EnvKind = "sandbox" | "production";
export type EnvModel = "dedicated" | "msp_shared";
export type DeliveryMode = "handoff" | "managed";
export type NodeRole = "standalone" | "search_head" | "shc_deployer" | "shc_member" | "cluster_manager" | "indexer" | "heavy_forwarder" | "deployment_server";
export type Customer = { id: string; name: string; sample_retention_days: number; environments: string[]; version: number; created_at: string; updated_at: string };
export type Environment = {
  id: string;
  name: string;
  kind: EnvKind;
  model: EnvModel | null;
  customer_id: string | null;
  customers: string[];
  sandbox_id: string | null;
  delivery_mode: DeliveryMode;
  connected: boolean;
  splunk_version: string | null;
  cim_version: string | null;
  health: Health;
  problems: string[];
  node_count: number;
  version: number;
  index_pattern?: string | null;
  version_mismatch_blocking?: boolean;
};
export type CheckStep = { name: string; ok: boolean; detail: string; fix: string };
export type NodeCheck = { ok: boolean; steps: CheckStep[] };
export type EnvNode = {
  id: string;
  host: string;
  management_url: string | null;
  roles: NodeRole[];
  serves: ("universal_forwarders" | "heavy_forwarders")[];
  customer_id: string | null;
  ds_node_id: string | null;
  verify_tls: boolean;
  ca_set: boolean;
  /** How it gets a package (design 7.1); decided by the engine. */
  receives: "never" | "via_ds" | "direct" | null;
  last_check: NodeCheck | null;
  last_checked_at: string | null;
  splunk_version: string | null;
  version: number;
  /** The sandbox lab's node, read from Settings, Sandbox Splunk: no node writes or tests here. */
  virtual: boolean;
};
export type EnvDetail = Environment & { nodes: EnvNode[]; linked: string[] };
export type CredentialKind = "search_token" | "deploy_token";
export type Credential = { node_id: string; host: string; kind: CredentialKind; set: boolean; updated_at: string | null; expires_at: string | null; days_left: number | null; last_verified_at: string | null };
export type ProposedNode = { host: string; management_url: string; roles: NodeRole[]; source: string };
export type CustomerIndexes = { allowlist: string[]; exceptions: string[] };
