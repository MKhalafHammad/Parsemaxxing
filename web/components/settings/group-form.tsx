"use client";

import { Lock } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useId, useState } from "react";

import { FormError, PasswordField } from "@/components/auth/fields";
import { AdminOnly, useSession } from "@/components/auth/session";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { Dialog } from "@/components/ui/dialog";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { api, ApiError, postJson, type JsonSchema, type SecretValue, type SettingField, type SettingSchema, type SettingsGroupSchema, type SettingsView } from "@/lib/api";
import { cn, when } from "@/lib/utils";

// The words for each setting (copy.md: sentence case, units named). Unknown fields fall back to
// their name, so a field the engine adds still shows.
export const LABELS: Record<string, string> = {
  base_url: "Base URL",
  model: "Model",
  api_key: "API key",
  run_token_ceiling: "Token cap per run",
  run_cost_cap_usd: "Cost cap per run (USD)",
  daily_cost_cap_usd: "Daily cost cap across providers (USD)",
  hosted_models_allowed: "Hosted models allowed",
  host: "Host",
  port: "Management port",
  search_token: "Search token",
  deploy_token: "Deploy token",
  test_index: "Test index",
  job_ingest_mb: "Ingest per run (MB)",
  daily_ingest_mb: "Ingest per day (MB)",
  daily_token_budget: "Daily token cap across providers",
  llm_slots: "Model calls at once",
  max_attempts: "Attempts per stage",
  age_recipient: "Backup encryption recipient (age)",
  require_mfa_admins: "Require MFA for admins",
  idle_timeout_minutes: "Idle timeout (minutes)",
  absolute_timeout_hours: "Session length (hours)",
  lockout_threshold: "Failed sign-ins before lockout",
  ip_lockout_threshold: "Failed sign-ins per client IP before lockout",
  lockout_base_seconds: "First lockout (seconds)",
  lockout_max_seconds: "Longest lockout (seconds)",
  failure_min_seconds: "Minimum time for a failed sign-in (seconds)",
  default_theme: "Default theme",
};
export const HINTS: Record<string, string> = {
  base_url: "The OpenAI-compatible endpoint, for example https://llm.example.com/v1.",
  model: "The model name the provider expects.",
  api_key: "Write-only: stored encrypted and never shown again.",
  host: "The sandbox Splunk's host name, for example splunk.example.com.",
  port: "The REST management port, usually 8089.",
  search_token: "A Splunk token for searches. Write-only.",
  deploy_token: "A Splunk token that can install test apps. Write-only.",
  test_index: "Test events go to an index that starts with pmx_.",
  default_theme: "Used until a person picks their own theme in the user menu.",
  idle_timeout_minutes: "People get a 2-minute warning before this.",
  run_token_ceiling: "A run stops at its next model call once it has used this many tokens.",
  run_cost_cap_usd: "Cost comes from each provider's prices per million tokens.",
  daily_token_budget: "When today's model calls reach this, runs wait until tomorrow (UTC).",
  daily_cost_cap_usd: "When today's cost reaches this, runs wait until tomorrow (UTC).",
  llm_slots: "Model calls at once across every worker. Each provider also has its own limit.",
  hosted_models_allowed: "Off: only on-prem providers may receive samples, and a run that would use a hosted provider does not start.",
};
const SOURCE: Record<string, string> = {
  default: "Default",
  platform: "Set at platform level",
  environment: "Set for this environment",
  client: "Set for this customer",
  "environment variable": "Managed by environment variable",
};
const ENUM_WORD: Record<string, string> = { system: "System", light: "Light", dark: "Dark" };

export const label = (name: string) => LABELS[name] ?? name.charAt(0).toUpperCase() + name.slice(1).replaceAll("_", " ");

let groupsCache: Promise<SettingsGroupSchema[]> | null = null;
/** GET /settings/groups, once per page load. */
export function settingsGroups(): Promise<SettingsGroupSchema[]> {
  groupsCache ??= api<SettingsGroupSchema[]>("/settings/groups").catch((e) => {
    groupsCache = null;
    throw e;
  });
  return groupsCache;
}

/** The field's schema without the "or null" wrapper, with $ref resolved. */
function resolved(s: JsonSchema, defs: Record<string, JsonSchema> = {}): { schema: JsonSchema; nullable: boolean } {
  let schema = s;
  let nullable = false;
  if (schema.anyOf) {
    const others = schema.anyOf.filter((x) => x.type !== "null");
    nullable = others.length < schema.anyOf.length;
    schema = others[0] ?? {};
  }
  if (schema.$ref) schema = defs[schema.$ref.split("/").pop() ?? ""] ?? {};
  return { schema, nullable };
}

type Kind = "boolean" | "integer" | "number" | "enum" | "string" | "other";
function kindOf(s: JsonSchema): Kind {
  if (s.enum) return "enum";
  const t = Array.isArray(s.type) ? s.type[0] : s.type;
  if (t === "boolean" || t === "integer" || t === "number" || t === "string") return t;
  return "other";
}

const shown = (v: unknown) => (v === null || v === undefined || v === "" ? "Not set" : typeof v === "boolean" ? (v ? "On" : "Off") : typeof v === "object" ? JSON.stringify(v) : String(v));

/** Which displayed field a 422 or 409 message names (messages name fields, never values). */
function fieldIn(message: string, names: string[]): string | null {
  const words = new Set(message.split(/[^a-z0-9_]+/));
  return names.find((n) => words.has(n)) ?? null;
}

export type GroupFormProps = {
  group: string;
  environment?: string;
  /** Fields to show, in order (default: all). */
  only?: string[];
  title?: string;
  description?: string;
  /** Changing a key field needs these secrets again in the same save (engine endpoint rule). */
  needsWith?: Record<string, string[]>;
  /** The `auth` group: a save asks for the admin's current password. */
  askPassword?: boolean;
  onSaved?: (view: SettingsView) => void;
  onDirty?: (dirty: boolean) => void;
  /** A save that is a security change asks first (copy.md "Confirmation dialogs"). */
  confirmSave?: (values: Record<string, unknown>) => { title: string; body: string; confirm: string } | null;
  headingLevel?: 2 | 3;
  children?: React.ReactNode;
};

/** One settings group as a form: each setting with its source, env-managed values read-only,
 * secrets write-only, saved on its own (expected_version) with a clear result. */
export function GroupForm({ group, environment = "", only, title, description, needsWith = {}, askPassword = false, onSaved, onDirty, confirmSave, headingLevel = 2, children }: GroupFormProps) {
  const { isAdmin } = useSession();
  const id = useId();
  const [schema, setSchema] = useState<SettingsGroupSchema | null>(null);
  const [view, setView] = useState<SettingsView | null>(null);
  const [loadError, setLoadError] = useState<string | Error>("");
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [opened, setOpened] = useState<Set<string>>(new Set());
  const [unset, setUnset] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<Record<string, string | Error>>({});
  const [formError, setFormError] = useState<string | Error>("");
  const [stale, setStale] = useState(false);
  const [saved, setSaved] = useState("");
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [passwordError, setPasswordError] = useState<string | Error>("");
  const [confirming, setConfirming] = useState<{ title: string; body: string; confirm: string } | null>(null);

  const q = environment ? `?environment=${encodeURIComponent(environment)}` : "";
  const load = useCallback(() => {
    Promise.all([settingsGroups(), api<SettingsView>(`/settings/${group}${q}`)]).then(([all, v]) => {
      setSchema(all.find((g) => g.group === group) ?? null);
      setView(v);
    }, setLoadError);
  }, [group, q]);
  useEffect(load, [load]);

  const fields: SettingSchema[] = (schema?.fields ?? []).filter((f) => view?.fields[f.name] && (!only || only.includes(f.name)));
  if (only) fields.sort((a, b) => only.indexOf(a.name) - only.indexOf(b.name));
  const changed = new Set([...Object.keys(draft), ...Object.keys(secrets).filter((k) => secrets[k] !== ""), ...unset]);
  const dirty = changed.size > 0;
  useEffect(() => onDirty?.(dirty), [dirty, onDirty]);

  // Secrets the engine will want again, because a key field changed (only those that are set).
  const required = new Set<string>();
  for (const [trigger, needed] of Object.entries(needsWith)) {
    if (trigger in draft) for (const n of needed) if ((view?.fields[n]?.value as SecretValue | undefined)?.set) required.add(n);
  }

  // An endpoint whose secret comes from a variable can't change here: the engine refuses it.
  const lockedBy: Record<string, string> = {};
  for (const [trigger, needed] of Object.entries(needsWith)) {
    const pinned = needed.find((n) => view?.fields[n]?.source === "environment variable");
    if (pinned) {
      const env = schema?.fields.find((f) => f.name === pinned)?.env;
      lockedBy[trigger] = `Can't be changed here: the ${label(pinned).toLowerCase()} comes from environment variable ${env ?? ""}. Change both in the engine's environment.`;
    }
  }

  function reset() {
    setDraft({});
    setSecrets({});
    setOpened(new Set());
    setUnset(new Set());
    setErrors({});
    setFormError("");
    setStale(false);
  }

  function body(): Record<string, unknown> | null {
    const values: Record<string, unknown> = {};
    const errs: Record<string, string> = {};
    for (const f of fields) {
      const name = f.name;
      if (f.secret) {
        const v = secrets[name] ?? "";
        if (v) values[name] = v;
        else if (required.has(name)) errs[name] = `Enter the ${label(name).toLowerCase()} again: the engine asks for it when ${Object.keys(needsWith).filter((t) => needsWith[t]!.includes(name) && t in draft).map((t) => label(t).toLowerCase()).join(" or ")} changes.`;
        continue;
      }
      if (!(name in draft)) continue;
      const { schema: s, nullable } = resolved(f.schema, schema?.defs);
      const raw = draft[name];
      const k = kindOf(s);
      if (k === "integer" || k === "number") {
        const text = String(raw).trim();
        if (text === "" && nullable) values[name] = null;
        else if (text === "" || Number.isNaN(Number(text)) || (k === "integer" && !Number.isInteger(Number(text)))) errs[name] = k === "integer" ? "Enter a whole number." : "Enter a number.";
        else values[name] = Number(text);
      } else if (k === "string" && nullable && String(raw).trim() === "") values[name] = null;
      else values[name] = raw;
    }
    setErrors(errs);
    if (Object.keys(errs).length) {
      setFormError("Check the highlighted settings.");
      return null;
    }
    return { values, unset: [...unset], expected_version: view?.version ?? 0, ...(environment ? { environment } : {}) };
  }

  async function save(currentPassword?: string) {
    const b = body();
    if (!b || !view) return;
    setBusy(true);
    setFormError("");
    setSaved("");
    try {
      const v = await postJson<SettingsView>(`/settings/${group}`, currentPassword === undefined ? b : { ...b, current_password: currentPassword }, "PUT");
      setView(v);
      reset();
      setAsking(false);
      setSaved("Saved. Running runs keep the settings they started with.");
      onSaved?.(v);
    } catch (e) {
      const err = e as Error;
      if (asking && err instanceof ApiError && (err.status === 401 || err.status === 403) && /password/i.test(err.message)) {
        setPasswordError(err);
        return;
      }
      setAsking(false);
      if (err instanceof ApiError && err.status === 409 && /changed/i.test(err.message)) setStale(true);
      const f = err instanceof ApiError ? fieldIn(err.message, fields.map((x) => x.name)) : null;
      if (f) setErrors({ [f]: err });
      setFormError(f ? "Check the highlighted settings." : err);
    } finally {
      setBusy(false);
    }
  }

  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!isAdmin || !dirty) return;
    if (askPassword) {
      if (!body()) return;
      setPasswordError("");
      setAsking(true);
    } else {
      const b = body();
      if (!b) return;
      const c = confirmSave?.(b.values as Record<string, unknown>) ?? null;
      if (c) setConfirming(c);
      else void save();
    }
  }

  const H = headingLevel === 2 ? "h2" : "h3";
  const headingId = `${id}-title`;
  return (
    <section aria-labelledby={title ? headingId : undefined} className="grid gap-4">
      {title && (
        <div>
          <H id={headingId} className="text-base font-semibold">
            {title}
          </H>
          {description && <p className="text-sm text-muted">{description}</p>}
        </div>
      )}
      {loadError ? (
        <div role="alert" className="text-sm text-bad">
          <ErrorText error={loadError} />
          <Button className="mt-2" size="sm" variant="outline" onClick={() => (setLoadError(""), load())}>
            Try again
          </Button>
        </div>
      ) : !view || !schema ? (
        <p aria-busy="true" className="text-sm text-muted">
          Loading…
        </p>
      ) : (
        <form onSubmit={submit} noValidate className="grid gap-4" aria-label={title ? `${title} settings` : undefined}>
          {fields.map((f) => (
            <SettingRow
              key={f.name}
              id={`${id}-${f.name}`}
              meta={f}
              field={view.fields[f.name]!}
              defs={schema.defs}
              editable={isAdmin && view.fields[f.name]!.settable_here && !view.fields[f.name]!.read_only && !lockedBy[f.name]}
              locked={lockedBy[f.name]}
              value={f.name in draft ? draft[f.name] : view.fields[f.name]!.value}
              onChange={(v) => setDraft((d) => ({ ...d, [f.name]: v }))}
              secret={secrets[f.name] ?? ""}
              onSecret={(v) => setSecrets((s) => ({ ...s, [f.name]: v }))}
              open={opened.has(f.name) || required.has(f.name)}
              onOpen={(o) =>
                setOpened((s) => {
                  const n = new Set(s);
                  if (o) n.add(f.name);
                  else {
                    n.delete(f.name);
                    setSecrets((x) => ({ ...x, [f.name]: "" }));
                  }
                  return n;
                })
              }
              required={required.has(f.name)}
              unset={unset.has(f.name)}
              onUnset={(u) =>
                setUnset((s) => {
                  const n = new Set(s);
                  if (u) n.add(f.name);
                  else n.delete(f.name);
                  return n;
                })
              }
              error={errors[f.name]}
            />
          ))}
          {dirty && (
            <p className="text-sm text-warn">
              You have unsaved changes.{" "}
              <button type="button" className="underline underline-offset-2" onClick={reset}>
                Discard changes
              </button>
            </p>
          )}
          <FormError error={formError} />
          {stale && (
            <Button type="button" size="sm" variant="outline" onClick={() => (reset(), load())}>
              Reload
            </Button>
          )}
          <p role="status" className="text-sm text-good empty:hidden">
            {saved}
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <AdminOnly>
              <Button type="submit" disabled={isAdmin && (!dirty || busy)}>
                {busy ? "Saving…" : "Save"}
              </Button>
            </AdminOnly>
            {children}
          </div>
        </form>
      )}
      <Confirm open={confirming !== null} onClose={() => setConfirming(null)} title={confirming?.title ?? ""} confirm={confirming?.confirm ?? ""} onConfirm={() => save()}>
        <p className="text-sm">{confirming?.body}</p>
      </Confirm>
      <Dialog open={asking} onClose={() => setAsking(false)} title="Confirm with your password" description="Changes to sign-in and session settings need your current password.">
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            void save(String(new FormData(e.currentTarget).get("current_password") ?? ""));
          }}
        >
          <PasswordField id="current_password" label="Your password" autoComplete="current-password" error={passwordError || undefined} />
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setAsking(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              Save
            </Button>
          </div>
        </form>
      </Dialog>
      {view && (
        <p className="text-[13px] text-muted">
          <Link className="underline underline-offset-2" href={`/settings/history?group=${group}${environment ? `&environment=${environment}` : ""}`}>
            History of these settings
          </Link>
        </p>
      )}
    </section>
  );
}

function SettingRow({
  id,
  meta,
  field,
  defs,
  editable,
  value,
  onChange,
  secret,
  onSecret,
  open,
  onOpen,
  required,
  unset,
  onUnset,
  error,
  locked,
}: {
  locked?: string;
  id: string;
  meta: SettingSchema;
  field: SettingField;
  defs?: Record<string, JsonSchema>;
  editable: boolean;
  value: unknown;
  onChange: (v: unknown) => void;
  secret: string;
  onSecret: (v: string) => void;
  open: boolean;
  onOpen: (o: boolean) => void;
  required: boolean;
  unset: boolean;
  onUnset: (u: boolean) => void;
  error?: string | Error;
}) {
  const name = label(meta.name);
  const hint = HINTS[meta.name];
  const { schema: s } = resolved(meta.schema, defs);
  const kind = kindOf(s);
  const describedBy = [hint && `${id}-hint`, `${id}-source`, error && `${id}-error`].filter(Boolean).join(" ");
  const source = (
    <span id={`${id}-source`} className="inline-flex flex-wrap items-center gap-1 text-[13px] text-muted">
      <Badge variant={field.source === "default" ? "default" : "running"}>
        {field.read_only && <Lock aria-hidden className="h-3 w-3" />}
        {SOURCE[field.source] ?? field.source}
      </Badge>
      {field.read_only && meta.env && <span className="font-mono">{meta.env}</span>}
      {unset && <span className="text-warn">Resets to inherited when you save.</span>}
    </span>
  );
  const resetButton = editable && field.set_here && !unset && (
    <button type="button" className="text-[13px] underline underline-offset-2" onClick={() => onUnset(true)}>
      Reset to inherited<span className="sr-only">: {name}</span>
    </button>
  );
  const below = (
    <>
      {locked && <p className="text-[13px] text-muted">{locked}</p>}
      {hint && (
        <p id={`${id}-hint`} className="text-[13px] text-subtle">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
    </>
  );

  if (meta.secret) {
    const sv = (field.value ?? { set: false, updated_at: null }) as SecretValue;
    const status = sv.set ? <>Set{sv.updated_at && <>, updated {when(sv.updated_at)}</>}</> : "Not set";
    return (
      <div className="grid gap-1" role="group" aria-label={`${name} setting`}>
        <span className="text-sm font-medium">
          {name}
          {required && <span className="font-normal text-warn"> (required again)</span>}
        </span>
        <span className="flex flex-wrap items-center gap-2 text-sm">
          {status} {source}
        </span>
        {editable &&
          (open || !sv.set ? (
            <div className="grid gap-1">
              <Label htmlFor={id} className="sr-only">
                {sv.set ? `New ${name.toLowerCase()}` : name}
              </Label>
              <div className="flex flex-wrap gap-2">
                <Input
                  id={id}
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  maxLength={8192}
                  value={secret}
                  onChange={(e) => onSecret(e.target.value)}
                  aria-describedby={describedBy}
                  aria-invalid={error ? true : undefined}
                  aria-required={required || undefined}
                  className="max-w-md flex-1"
                />
                {sv.set && !required && (
                  <Button type="button" size="sm" variant="outline" onClick={() => onOpen(false)}>
                    Keep the current {name.toLowerCase()}
                  </Button>
                )}
              </div>
            </div>
          ) : (
            <span className="flex flex-wrap gap-3">
              <Button type="button" size="sm" variant="outline" onClick={() => onOpen(true)}>
                Change…<span className="sr-only"> {name}</span>
              </Button>
              {resetButton}
            </span>
          ))}
        {below}
      </div>
    );
  }

  if (!editable || kind === "other") {
    return (
      <div className="grid gap-1">
        <span className="text-sm font-medium" id={`${id}-label`}>
          {name}
        </span>
        <span className="flex flex-wrap items-center gap-2 text-sm">
          <span className={cn("break-all", typeof value === "object" && value !== null && "font-mono text-[13px]")}>
            {shown(value)}
          </span>
          {source}
          {resetButton}
        </span>
        {below}
      </div>
    );
  }

  const common = { id, "aria-describedby": describedBy, "aria-invalid": error ? true : undefined } as const;
  return (
    <div className="grid gap-1">
      {kind === "boolean" ? (
        <label htmlFor={id} className="flex items-center gap-2 text-sm font-medium">
          <input type="checkbox" {...common} checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} className="h-4 w-4 accent-[var(--focus)]" />
          {name}
        </label>
      ) : (
        <Label htmlFor={id}>{name}</Label>
      )}
      {kind === "enum" && (
        <select {...common} value={String(value ?? "")} onChange={(e) => onChange(e.target.value)} className="h-9 max-w-md rounded-md border border-line-strong bg-surface-solid px-2 text-sm">
          {(s.enum ?? []).map((o) => (
            <option key={String(o)} value={String(o)}>
              {ENUM_WORD[String(o)] ?? String(o)}
            </option>
          ))}
        </select>
      )}
      {(kind === "integer" || kind === "number") && (
        <Input
          {...common}
          type="number"
          inputMode={kind === "integer" ? "numeric" : "decimal"}
          step={kind === "integer" ? 1 : "any"}
          min={s.minimum ?? s.exclusiveMinimum}
          max={s.maximum ?? s.exclusiveMaximum}
          value={value === null || value === undefined ? "" : String(value)}
          onChange={(e) => onChange(e.target.value)}
          className="max-w-48"
        />
      )}
      {kind === "string" && (
        <Input
          {...common}
          type="text"
          autoComplete="off"
          spellCheck={false}
          maxLength={s.maxLength ?? 2048}
          value={value === null || value === undefined ? "" : String(value)}
          onChange={(e) => onChange(e.target.value)}
          className="max-w-xl"
        />
      )}
      <span className="flex flex-wrap items-center gap-3">
        {source}
        {resetButton}
      </span>
      {below}
    </div>
  );
}
