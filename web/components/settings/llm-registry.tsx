"use client";

import { Circle, CircleCheck, CircleX, Cloud, OctagonX, Server, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import { ActorChip } from "@/components/actors/actor";
import { FormError } from "@/components/auth/fields";
import { AdminOnly, useSession } from "@/components/auth/session";
import { useNeedsYou } from "@/components/shell/needs-you";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { Dialog } from "@/components/ui/dialog";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { actor } from "@/lib/actors";
import { api, ApiError, postJson, type AgentAssignment, type BlockedBy, type Hosting, type LlmKind, type LlmPreset, type LlmProvider, type ProbeResult, type ProviderFields } from "@/lib/api";
import { when } from "@/lib/utils";

const SELECT = "h-9 w-full max-w-md rounded-md border border-line-strong bg-surface-solid px-2 text-sm";
export const KIND_WORD: Record<LlmKind, string> = { openai_compatible: "OpenAI-compatible", azure_openai: "Azure OpenAI", anthropic: "Anthropic" };
const MODE_WORD: Record<string, string> = { json_schema: "JSON schema (strict)", tool_call: "Tool call", json_mode: "JSON mode plus validation" };
const PLANNED_PHASE: Record<string, number> = { router: 23, drift_analyst: 22 };
const usd = (n: number) => `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
export const passing = (p: LlmProvider) => p.probe?.ok === true;

/** What an admin should know about a saved provider: plain http, and hosted with no prices. */
function providerWarnings(p: Pick<ProviderFields, "base_url" | "hosting" | "price_in_per_mtok" | "price_out_per_mtok">): string[] {
  const w: string[] = [];
  if (/^http:/i.test(p.base_url))
    w.push(p.hosting === "hosted" ? "Plain http:// for a hosted provider: the engine refuses it. Use https://." : "Plain http://: requests and samples cross the network unencrypted.");
  if (p.hosting === "hosted" && p.price_in_per_mtok === 0 && p.price_out_per_mtok === 0) w.push("Prices are 0, so cost caps can't apply to this provider.");
  return w;
}

function Warnings({ items }: { items: React.ReactNode[] }) {
  if (!items.length) return null;
  return (
    <ul className="mt-1 grid gap-1">
      {items.map((t, i) => (
        <li key={i} className="flex items-start gap-1 text-[13px] text-warn">
          <TriangleAlert aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            <span className="font-semibold">Warning:</span> {t}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function HostingWord({ hosting }: { hosting: Hosting }) {
  const Icon = hosting === "on_prem" ? Server : Cloud;
  return (
    <span className="inline-flex items-center gap-1 whitespace-nowrap">
      <Icon aria-hidden className="h-4 w-4 text-muted" /> {hosting === "on_prem" ? "On-prem" : "Hosted"}
    </span>
  );
}

function ProbeBadge({ probe }: { probe: ProbeResult | null }) {
  if (!probe)
    return (
      <Badge>
        <Circle aria-hidden className="h-3.5 w-3.5" /> Not tested
      </Badge>
    );
  return (
    <Badge variant={probe.ok ? "good" : "bad"} className="w-fit">
      {probe.ok ? <CircleCheck aria-hidden className="h-3.5 w-3.5" /> : <CircleX aria-hidden className="h-3.5 w-3.5" />}
      {probe.ok ? "Passed" : "Failed"}
    </Badge>
  );
}

/** The capability probe's answer: every structured-output mode tried, in order. */
function ProbeDetail({ name, probe }: { name: string; probe: ProbeResult }) {
  return (
    <div role="group" aria-label={`Test result: ${name}`} className="grid gap-2 rounded-lg bg-surface-2 p-3 text-sm">
      <p className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{name}</span>
        <ProbeBadge probe={probe} />
      </p>
      <ul className="grid gap-1" aria-label="Modes tried">
        {probe.tries.map((t, i) => (
          <li key={i} className="flex flex-wrap items-center gap-2">
            <span className="w-52 font-medium">{MODE_WORD[t.mode] ?? t.mode}</span>
            {t.ok ? (
              <span className="inline-flex items-center gap-1 text-good">
                <CircleCheck aria-hidden className="h-4 w-4" /> Worked
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 text-bad">
                <CircleX aria-hidden className="h-4 w-4" /> Didn&apos;t work
              </span>
            )}
            {t.error && <span className="break-all text-muted">{t.error}</span>}
          </li>
        ))}
      </ul>
      <p className="text-[13px] text-muted">
        {probe.ok && probe.mode ? `Uses ${MODE_WORD[probe.mode] ?? probe.mode} · ` : ""}
        {probe.latency_ms.toLocaleString()} ms · {probe.usage.input_tokens + probe.usage.output_tokens} tokens · {usd(probe.usage.cost_usd)}
        {!probe.ok && " · Agents can't use this provider until a test passes."}
      </p>
    </div>
  );
}

type Draft = Record<keyof ProviderFields, string>;
const NUMERIC = ["timeout_s", "concurrency", "context_window", "max_output_tokens", "price_in_per_mtok", "price_out_per_mtok"] as const;
const ADVANCED = new Set<string>(NUMERIC);
const toDraft = (p: Partial<ProviderFields>): Draft =>
  Object.fromEntries(
    (["id", "name", "kind", "preset", "base_url", "model", "azure_deployment", "azure_api_version", "hosting", ...NUMERIC] as const).map((k) => [k, p[k] === null || p[k] === undefined ? "" : String(p[k])]),
  ) as Draft;
const NEW: Partial<ProviderFields> = { kind: "openai_compatible", hosting: "hosted", timeout_s: 120, concurrency: 2, price_in_per_mtok: 0, price_out_per_mtok: 0 };

/** Client-side checks that mirror the engine's rules (llm/types.py); the engine decides. */
function check(d: Draft, editing: LlmProvider | null, key: string): Record<string, string> {
  const e: Record<string, string> = {};
  if (!editing && !/^[a-z0-9][a-z0-9_-]{0,62}$/.test(d.id)) e.id = "Use 1 to 63 lowercase letters, digits, hyphens or underscores, starting with a letter or digit (for example acme-gpt).";
  if (!d.name.trim()) e.name = "Enter a name, up to 100 characters.";
  try {
    if (!/^https?:$/.test(new URL(d.base_url).protocol)) throw new Error();
    if (d.hosting === "hosted" && /^http:/i.test(d.base_url)) e.base_url = "A hosted provider needs https://.";
  } catch {
    e.base_url = d.base_url.includes("<resource>") ? "Replace <resource> with your Azure resource name." : "Enter the full URL, starting with https:// or http:// (for example https://llm.example.com/v1).";
  }
  if (!d.model.trim()) e.model = "Enter the model name the provider expects.";
  if (d.kind === "azure_openai") {
    if (!d.azure_deployment.trim()) e.azure_deployment = "Enter the Azure deployment name.";
    if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}[a-z-]*$/.test(d.azure_api_version)) e.azure_api_version = "Enter the API version date, for example 2024-10-21.";
  }
  const num = (k: (typeof NUMERIC)[number], ok: (n: number) => boolean, rule: string, optional = false) => {
    const t = d[k].trim();
    if (optional && t === "") return;
    if (t === "" || !ok(Number(t))) e[k] = rule;
  };
  num("timeout_s", (n) => n > 0 && n <= 900, "Enter seconds above 0, at most 900.");
  num("concurrency", (n) => Number.isInteger(n) && n >= 1 && n <= 64, "Enter a whole number from 1 to 64.");
  num("context_window", (n) => Number.isInteger(n) && n >= 1, "Enter a whole number of tokens, or leave it empty.", true);
  num("max_output_tokens", (n) => Number.isInteger(n) && n >= 1, "Enter a whole number of tokens, or leave it empty.", true);
  num("price_in_per_mtok", (n) => n >= 0, "Enter a price of 0 or more.");
  num("price_out_per_mtok", (n) => n >= 0, "Enter a price of 0 or more.");
  if (editing?.api_key_set && d.base_url !== editing.base_url && !key) e.api_key = "Enter the API key again: the engine asks for it when the base URL changes.";
  return e;
}

function body(d: Draft): ProviderFields {
  const n = (k: (typeof NUMERIC)[number]) => (d[k].trim() === "" ? null : Number(d[k]));
  const azure = d.kind === "azure_openai";
  return {
    id: d.id,
    name: d.name.trim(),
    kind: d.kind as LlmKind,
    preset: d.preset || null,
    base_url: d.base_url.trim(),
    model: d.model.trim(),
    azure_deployment: azure ? d.azure_deployment.trim() : null,
    azure_api_version: azure ? d.azure_api_version.trim() : null,
    hosting: d.hosting as Hosting,
    timeout_s: n("timeout_s")!,
    concurrency: n("concurrency")!,
    context_window: n("context_window"),
    max_output_tokens: n("max_output_tokens"),
    price_in_per_mtok: n("price_in_per_mtok")!,
    price_out_per_mtok: n("price_out_per_mtok")!,
  };
}

/** Add or edit a provider. Mounted fresh each time the dialog opens, so nothing typed survives it. */
function ProviderForm({ editing, presets, onDone }: { editing: LlmProvider | null; presets: LlmPreset[]; onDone: (p: LlmProvider, message: string) => void }) {
  const uid = useId();
  const [d, setD] = useState<Draft>(() => toDraft(editing ?? NEW));
  const [key, setKey] = useState("");
  const [keyOpen, setKeyOpen] = useState(!editing?.api_key_set);
  const [advanced, setAdvanced] = useState(false);
  const [errors, setErrors] = useState<Record<string, string | Error>>({});
  const [formError, setFormError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const set = (k: keyof Draft) => (v: string) => setD((x) => ({ ...x, [k]: v }));
  const keyRequired = Boolean(editing?.api_key_set && d.base_url !== editing.base_url);

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const errs = check(d, editing, key);
    setErrors(errs);
    if (Object.keys(errs).some((k) => ADVANCED.has(k))) setAdvanced(true);
    if (Object.keys(errs).length) {
      setFormError("Check the highlighted fields.");
      return;
    }
    setBusy(true);
    setFormError("");
    try {
      const b = { ...body(d), ...(key ? { api_key: key } : {}) };
      const p = editing
        ? await postJson<LlmProvider>(`/llm/providers/${encodeURIComponent(editing.id)}`, { ...b, expected_version: editing.version }, "PUT")
        : await postJson<LlmProvider>("/llm/providers", b);
      setKey("");
      onDone(
        p,
        !editing
          ? `Added ${p.name}. Test it before you assign it to an agent.`
          : editing.probe && !p.probe
            ? `Saved ${p.name}. Its test result was cleared because the URL, kind or model changed: test it again.`
            : `Saved ${p.name}.`,
      );
    } catch (err) {
      // Engine messages name fields, never values (the same rule as the settings forms).
      const words = err instanceof ApiError ? new Set(err.message.split(/[^a-z0-9_]+/)) : new Set<string>();
      const f = [...Object.keys(d), "api_key"].find((k) => words.has(k));
      if (f) {
        setErrors({ [f]: err as Error });
        if (ADVANCED.has(f)) setAdvanced(true);
      }
      setFormError(f ? "Check the highlighted fields." : (err as Error));
    } finally {
      setBusy(false);
    }
  }

  const field = (k: keyof Draft | "api_key", label: string, input: React.ReactNode, hint?: string) => {
    const id = `${uid}-${k}`;
    return (
      <div className="grid gap-1">
        <Label htmlFor={id}>{label}</Label>
        {input}
        {hint && (
          <p id={`${id}-hint`} className="text-[13px] text-subtle">
            {hint}
          </p>
        )}
        {errors[k] && (
          <p id={`${id}-error`} className="text-sm text-bad">
            <ErrorText error={errors[k]} />
          </p>
        )}
      </div>
    );
  };
  const attrs = (k: keyof Draft | "api_key", hint = false) => {
    const id = `${uid}-${k}`;
    const by = [hint && `${id}-hint`, errors[k] && `${id}-error`].filter(Boolean).join(" ");
    return { id, "aria-describedby": by || undefined, "aria-invalid": errors[k] ? true : undefined } as const;
  };
  const text = (k: keyof Draft, label: string, hint?: string, extra: React.InputHTMLAttributes<HTMLInputElement> = {}) =>
    field(k, label, <Input {...attrs(k, Boolean(hint))} type="text" autoComplete="off" spellCheck={false} value={d[k]} onChange={(e) => set(k)(e.target.value)} {...extra} />, hint);
  const number = (k: (typeof NUMERIC)[number], label: string, step: string) =>
    field(k, label, <Input {...attrs(k)} type="number" inputMode={step === "1" ? "numeric" : "decimal"} step={step} min={0} value={d[k]} onChange={(e) => set(k)(e.target.value)} className="max-w-48" />);

  return (
    <form onSubmit={submit} noValidate className="grid gap-4" aria-label={editing ? `Edit ${editing.name}` : "New provider"}>
      {editing && editing.used_by.length > 0 && (
        <p className="text-sm text-muted">
          Used by {editing.used_by.map((a) => actor(a).name).join(", ")}. Changing the base URL, kind or model clears its test.
          {editing.hosting === "on_prem" && d.hosting === "hosted" && <span className="block text-warn">These agents will send samples to a hosted provider.</span>}
        </p>
      )}
      {field(
        "preset",
        "Preset",
        <select
          {...attrs("preset", true)}
          className={SELECT}
          value={d.preset}
          onChange={(e) => {
            const p = presets.find((x) => x.name === e.target.value);
            setD((x) => (p ? { ...x, preset: p.name, kind: p.kind, base_url: p.base_url, hosting: p.hosting } : { ...x, preset: "" }));
          }}
        >
          <option value="">None (enter the details)</option>
          {presets.map((p) => (
            <option key={p.name} value={p.name}>
              {p.name}
            </option>
          ))}
        </select>,
        "Fills the kind, base URL and hosting. Check the base URL: some presets need your resource name.",
      )}
      {text("name", "Name", undefined, { maxLength: 100 })}
      {editing ? (
        <p className="text-sm">
          <span className="font-medium">ID</span> <span className="font-mono">{editing.id}</span>
        </p>
      ) : (
        text("id", "ID", "Lowercase letters, digits, hyphens or underscores. It can't change later.", { maxLength: 63 })
      )}
      {field(
        "kind",
        "Kind",
        <select {...attrs("kind")} className={SELECT} value={d.kind} onChange={(e) => set("kind")(e.target.value)}>
          {Object.entries(KIND_WORD).map(([k, w]) => (
            <option key={k} value={k}>
              {w}
            </option>
          ))}
        </select>,
      )}
      {text("base_url", "Base URL", "For example https://llm.example.com/v1.", { maxLength: 2083 })}
      {keyRequired && <p className="text-[13px] text-warn">A new base URL needs the API key again.</p>}
      {text("model", "Model", "The model name the provider expects.", { maxLength: 200 })}
      {d.kind === "azure_openai" && (
        <>
          {text("azure_deployment", "Azure deployment name", undefined, { maxLength: 200 })}
          {text("azure_api_version", "Azure API version", "For example 2024-10-21.", { maxLength: 40 })}
        </>
      )}
      <fieldset className="grid gap-1">
        <legend className="text-sm font-medium">Hosting</legend>
        {(["hosted", "on_prem"] as const).map((h) => (
          <label key={h} className="flex items-center gap-2 text-sm">
            <input type="radio" name={`${uid}-hosting`} value={h} checked={d.hosting === h} onChange={() => set("hosting")(h)} className="h-4 w-4 accent-[var(--focus)]" />
            {h === "hosted" ? "Hosted: samples leave your network, unmasked until masking lands (Phase 21)" : "On-prem: samples stay on your network"}
          </label>
        ))}
        <p className="text-[13px] text-subtle">A customer whose data policy forbids hosted models can only use on-prem providers.</p>
      </fieldset>
      <div className="grid gap-1" role="group" aria-label="API key setting">
        <span className="text-sm font-medium">
          API key{keyRequired && <span className="font-normal text-warn"> (required again)</span>}
        </span>
        {editing && (
          <span className="text-sm">
            {editing.api_key_set ? <>Set{editing.api_key_updated_at && <>, updated {when(editing.api_key_updated_at)}</>}</> : "Not set"}
          </span>
        )}
        {keyOpen || keyRequired ? (
          <>
            <Label htmlFor={`${uid}-api_key`} className="sr-only">
              {editing?.api_key_set ? "New API key" : "API key"}
            </Label>
            <div className="flex flex-wrap gap-2">
              <Input {...attrs("api_key", true)} type="password" autoComplete="off" spellCheck={false} maxLength={8192} value={key} onChange={(e) => setKey(e.target.value)} className="max-w-md flex-1" />
              {editing?.api_key_set && !keyRequired && (
                <Button type="button" size="sm" variant="outline" onClick={() => (setKey(""), setKeyOpen(false))}>
                  Keep the current API key
                </Button>
              )}
            </div>
            <p id={`${uid}-api_key-hint`} className="text-[13px] text-subtle">
              Write-only: stored encrypted and never shown again. Leave it empty for a provider without a key.
            </p>
          </>
        ) : (
          <Button type="button" size="sm" variant="outline" className="w-fit" onClick={() => setKeyOpen(true)}>
            Change…<span className="sr-only"> API key</span>
          </Button>
        )}
        {errors.api_key && (
          <p id={`${uid}-api_key-error`} className="text-sm text-bad">
            <ErrorText error={errors.api_key} />
          </p>
        )}
      </div>
      <details open={advanced} onToggle={(e) => setAdvanced(e.currentTarget.open)} className="rounded-lg border border-line p-3">
        <summary className="cursor-pointer text-sm font-medium">Advanced: timeout, concurrency, context window, max output tokens, prices</summary>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          {number("timeout_s", "Timeout (seconds)", "any")}
          {number("concurrency", "Calls at once", "1")}
          {number("context_window", "Context window (tokens)", "1")}
          {number("max_output_tokens", "Max output tokens", "1")}
          {number("price_in_per_mtok", "Input price per million tokens (USD)", "any")}
          {number("price_out_per_mtok", "Output price per million tokens (USD)", "any")}
        </div>
      </details>
      <FormError error={formError} />
      <div className="flex justify-end gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : editing ? "Save provider" : "Add provider"}
        </Button>
      </div>
    </form>
  );
}

export function ProviderDialog({ open, editing, presets, onClose, onDone }: { open: boolean; editing: LlmProvider | null; presets: LlmPreset[]; onClose: () => void; onDone: (p: LlmProvider, message: string) => void }) {
  return (
    <Dialog open={open} onClose={onClose} title={editing ? `Edit ${editing.name}` : "Add provider"} description="Test the provider after saving: agents can only use a provider that passed its test.">
      <ProviderForm editing={editing} presets={presets} onDone={onDone} />
    </Dialog>
  );
}

/** The providers table: Test (capability probe), Edit…, Remove…; the v1 row is edited on its own form. */
export function ProvidersTable({ providers, onEdit, onChanged, onMessage }: { providers: LlmProvider[]; onEdit: (p: LlmProvider) => void; onChanged: () => void; onMessage: (m: string) => void }) {
  const { isAdmin } = useSession();
  const [testing, setTesting] = useState("");
  const [tested, setTested] = useState<{ id: string; probe: ProbeResult } | null>(null);
  const [testError, setTestError] = useState<string | Error>("");
  const [deleting, setDeleting] = useState<LlmProvider | null>(null);
  const resultRef = useRef<HTMLDivElement>(null);
  // The evidence for a lower row would be below the fold: bring it into view.
  useEffect(() => {
    if (tested) resultRef.current?.scrollIntoView({ block: "nearest" });
  }, [tested]);

  async function test(p: LlmProvider) {
    if (testing) return;
    setTesting(p.id);
    setTestError("");
    setTested(null);
    try {
      setTested({ id: p.id, probe: await postJson<ProbeResult>(`/llm/providers/${encodeURIComponent(p.id)}/test`, {}) });
      onChanged();
    } catch (e) {
      setTestError(e as Error);
    } finally {
      setTesting("");
    }
  }

  if (providers.length === 0)
    return <p className="p-4 text-sm text-muted">{isAdmin ? "No providers yet. Add the model your agents should use." : "No providers yet. An admin adds them."}</p>;
  const testedName = providers.find((p) => p.id === tested?.id)?.name ?? tested?.id ?? "";
  return (
    <>
      <Table aria-label="Providers">
        <THead>
          <Tr>
            <Th scope="col" className="pl-4">Name</Th>
            <Th scope="col">Kind and preset</Th>
            <Th scope="col">Model</Th>
            <Th scope="col">Hosting</Th>
            <Th scope="col">Last test</Th>
            <Th scope="col">Limits</Th>
            <Th scope="col">Used by</Th>
            <Th scope="col" className="pr-4">
              <span className="sr-only">Actions</span>
            </Th>
          </Tr>
        </THead>
        <TBody>
          {providers.map((p) => {
            const v1 = p.source === "v1";
            return (
              <Tr key={p.id}>
                <Td className="pl-4">
                  <span className="block font-medium">{p.name}</span>
                  <span className="block font-mono text-[13px] text-muted">{p.id}</span>
                  {v1 && <Badge className="mt-1">Default (v1 settings)</Badge>}
                  <Warnings items={p.problem ? [p.problem] : providerWarnings(p)} />
                </Td>
                <Td>
                  {KIND_WORD[p.kind] ?? p.kind}
                  {p.preset && <span className="block text-[13px] text-muted">{p.preset}</span>}
                </Td>
                <Td className="break-all font-mono text-[13px]">{p.model}</Td>
                <Td>
                  <HostingWord hosting={p.hosting} />
                </Td>
                <Td>{v1 ? <span className="text-[13px] text-muted">Test it on the default provider form below.</span> : <ProbeBadge probe={p.probe} />}</Td>
                <Td className="tabular-nums">
                  <span className="block">{p.concurrency} at once</span>
                  <span className="block whitespace-nowrap text-[13px] text-muted">
                    {usd(p.price_in_per_mtok)} in · {usd(p.price_out_per_mtok)} out
                  </span>
                  <span className="sr-only">per million tokens</span>
                </Td>
                <Td>{p.used_by.length ? p.used_by.map((a) => actor(a).name).join(", ") : <span className="text-muted">No agent</span>}</Td>
                <Td className="pr-4">
                  {v1 ? (
                    <span className="text-[13px] text-muted">Read-only here</span>
                  ) : (
                    <span className="grid justify-items-start gap-2">
                      <AdminOnly>
                        <Button size="sm" variant="outline" onClick={() => void test(p)}>
                          {testing === p.id ? "Testing…" : "Test"}
                          <span className="sr-only"> {p.name}</span>
                        </Button>
                      </AdminOnly>
                      <AdminOnly>
                        <Button size="sm" variant="outline" onClick={() => onEdit(p)}>
                          Edit…<span className="sr-only"> {p.name}</span>
                        </Button>
                      </AdminOnly>
                      {p.used_by.length > 0 && isAdmin ? (
                        <span className="max-w-40 text-[13px] text-muted">In use: assign another provider to remove it.</span>
                      ) : (
                        <AdminOnly>
                          <Button size="sm" variant="destructive" onClick={() => setDeleting(p)}>
                            Remove…<span className="sr-only"> {p.name}</span>
                          </Button>
                        </AdminOnly>
                      )}
                    </span>
                  )}
                </Td>
              </Tr>
            );
          })}
        </TBody>
      </Table>
      <div ref={resultRef} aria-live="polite" className="grid gap-2 px-4 pb-4 empty:hidden">
        {testing && <p className="text-sm text-muted">Testing {providers.find((p) => p.id === testing)?.name}: one tiny call per mode, at most the provider&apos;s timeout.</p>}
        {testError && (
          <p role="alert" className="text-sm text-bad">
            <ErrorText error={testError} />
          </p>
        )}
        {tested && <ProbeDetail name={testedName} probe={tested.probe} />}
      </div>
      <Confirm
        open={deleting !== null}
        onClose={() => setDeleting(null)}
        title={`Remove provider ${deleting?.name ?? ""}?`}
        confirm="Remove provider"
        destructive
        onConfirm={async () => {
          const p = deleting!;
          await api(`/llm/providers/${encodeURIComponent(p.id)}`, { method: "DELETE" });
          onMessage(`Removed ${p.name} and its stored API key.`);
          onChanged();
        }}
      >
        <p className="text-sm">Removes the provider and deletes its stored API key. Past runs keep their record of the model they used.</p>
      </Confirm>
    </>
  );
}

function scopeWords(b: BlockedBy): string {
  if (b.client && b.environment) return `${b.client}'s data policy on ${b.environment}`;
  if (b.client) return `${b.client}'s data policy`;
  if (b.environment) return `the data policy of ${b.environment}`;
  return "the platform data policy";
}

function AgentRow({ a, providers, onSaved }: { a: AgentAssignment; providers: LlmProvider[]; onSaved: (m: string) => void }) {
  const { isAdmin } = useSession();
  const [primary, setPrimary] = useState(a.primary ?? "");
  const [fallback, setFallback] = useState(a.fallback ?? "");
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const name = actor(a.agent).name;
  const byId = (id: string) => providers.find((p) => p.id === id);
  const dirty = primary !== (a.primary ?? "") || fallback !== (a.fallback ?? "");
  // Saved providers that would stop a run: the engine refuses to start one on an untested provider.
  const untested = [a.primary, a.fallback].map((id) => (id ? byId(id) : undefined)).filter((p): p is LlmProvider => !!p && p.source !== "v1" && !passing(p));
  const uid = useId();

  if (!a.built) {
    return (
      <Tr>
        <Td className="pl-4">
          <ActorChip id={a.agent} />
        </Td>
        <Td colSpan={4} className="pr-4 text-muted">
          Planned (Phase {PLANNED_PHASE[a.agent] ?? "later"})
        </Td>
      </Tr>
    );
  }

  // An untested provider can't be chosen; one already saved stays shown so the row is truthful.
  const options = (saved: string | null, exclude: string) =>
    providers
      .filter((p) => p.id !== exclude)
      .map((p) => {
        const ok = passing(p) || p.source === "v1"; // the v1 default is tested on its own form
        return (
          <option key={p.id} value={p.id} disabled={!ok && p.id !== saved}>
            {p.name} ({p.hosting === "on_prem" ? "on-prem" : "hosted"}){!ok && (p.probe ? ": test failed" : ": not tested")}
          </option>
        );
      });

  async function save() {
    if (!isAdmin || !dirty || busy) return;
    setBusy(true);
    setError("");
    try {
      await postJson(`/llm/agents/${a.agent}`, { primary: primary || null, fallback: fallback || null, expected_version: a.version }, "PUT");
      onSaved(`Saved the models for ${name}.`);
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Tr>
      <Td className="pl-4">
        <ActorChip id={a.agent} />
      </Td>
      <Td>
        <Label htmlFor={`${uid}-p`} className="sr-only">
          Primary model for {name}
        </Label>
        <select id={`${uid}-p`} className={`${SELECT} min-w-52`} value={primary} disabled={!isAdmin} onChange={(e) => (setPrimary(e.target.value), e.target.value === fallback && setFallback(""))}>
          {!primary && (
            <option value="" disabled>
              {providers.length ? "Not assigned" : "Add and test a provider first"}
            </option>
          )}
          {options(a.primary, "")}
        </select>
      </Td>
      <Td>
        <Label htmlFor={`${uid}-f`} className="sr-only">
          Fallback model for {name}
        </Label>
        <select id={`${uid}-f`} className={`${SELECT} min-w-52`} value={fallback} disabled={!isAdmin} aria-describedby="fallback-rule" onChange={(e) => setFallback(e.target.value)}>
          <option value="">No fallback</option>
          {options(a.fallback, primary)}
        </select>
      </Td>
      <Td>
        {!a.primary || a.blocked_by.length || untested.length ? (
          <ul className="grid gap-1">
            {!a.primary && (
              <li className="flex items-start gap-1 text-warn">
                <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
                <span>
                  <span className="font-semibold">Warning:</span> Runs can&apos;t start: no model assigned.
                </span>
              </li>
            )}
            {untested.map((p) => (
              <li key={p.id} className="flex items-start gap-1 text-warn">
                <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
                <span>
                  <span className="font-semibold">Warning:</span> {p.name} {p.probe ? "failed its last test" : "isn't tested (a change to its URL, kind or model clears the test)"}. Runs can&apos;t start until it passes: test it.
                </span>
              </li>
            ))}
            {a.blocked_by.map((b, i) => (
              <li key={i} className="flex items-start gap-1 text-warn">
                <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
                <span>
                  <span className="font-semibold">Warning:</span> {b.client || b.environment ? `Runs for ${b.client || b.environment}` : "Runs"} can&apos;t start: {scopeWords(b)} allows only on-prem models, and {byId(b.provider)?.name ?? b.provider} is hosted.{" "}
                  <Link className="underline underline-offset-2" href="/settings/data-policies">
                    Open Data policies
                  </Link>
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <span className="inline-flex items-center gap-1 text-good">
            <CircleCheck aria-hidden className="h-4 w-4" /> Ready
          </span>
        )}
      </Td>
      <Td className="pr-4">
        <AdminOnly>
          <Button size="sm" variant="outline" disabled={isAdmin && (!dirty || busy || !primary)} onClick={() => void save()}>
            {busy ? "Saving…" : "Save"}
            <span className="sr-only"> models for {name}</span>
          </Button>
        </AdminOnly>
        {error && (
          <p role="alert" className="mt-1 text-sm text-bad">
            <ErrorText error={error} />
          </p>
        )}
      </Td>
    </Tr>
  );
}

export function AgentsTable({ agents, providers, onSaved }: { agents: AgentAssignment[]; providers: LlmProvider[]; onSaved: (m: string) => void }) {
  return (
    <>
      <Table aria-label="Agents">
        <THead>
          <Tr>
            <Th scope="col" className="pl-4">Agent</Th>
            <Th scope="col">Primary model</Th>
            <Th scope="col">Fallback</Th>
            <Th scope="col">Status</Th>
            <Th scope="col" className="pr-4">
              <span className="sr-only">Actions</span>
            </Th>
          </Tr>
        </THead>
        <TBody>
          {agents.map((a) => (
            // Keyed by version: a saved change resets the row's draft to the engine's answer.
            <AgentRow key={`${a.agent}-${a.version}`} a={a} providers={providers} onSaved={onSaved} />
          ))}
        </TBody>
      </Table>
      <p id="fallback-rule" className="px-4 pb-4 pt-2 text-[13px] text-subtle">
        The fallback is used only on infrastructure errors, never to retry bad output, and only where the data policy allows it. Only providers that passed their test can be chosen.
      </p>
    </>
  );
}

/** The kill switch and its state banner (POST /admin/kill, existing route). */
export function KillSwitch({ on: state, failed = false, onChange }: { on: boolean | null; failed?: boolean; onChange: (on: boolean) => void }) {
  const [asking, setAsking] = useState(false);
  const { reload } = useNeedsYou();
  if (state === null && !failed) return null;
  // State unknown (the read failed): the stop control stays available; POST /admin/kill is idempotent.
  const on = state === true;
  return (
    <section aria-labelledby="kill-title" className={on ? "glass border border-bad p-4" : "glass p-4"}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="status">
          <h2 id="kill-title" className="flex items-center gap-2 text-base font-semibold">
            {state === null ? <TriangleAlert aria-hidden className="h-5 w-5 text-warn" /> : on ? <OctagonX aria-hidden className="h-5 w-5 text-bad" /> : <CircleCheck aria-hidden className="h-5 w-5 text-good" />}
            {state === null ? "Couldn't read the kill switch state." : on ? "Model calls are stopped" : "Model calls are on"}
          </h2>
          <p className="text-sm text-muted">
            {state === null ? "You can still stop all model calls." : on ? "An admin turned on the kill switch. Every run waits at its next model call; no data is lost." : "The kill switch stops every model call at once, for every provider."}
          </p>
        </div>
        <AdminOnly>
          <Button variant={on ? "outline" : "destructive"} onClick={() => setAsking(true)}>
            {on ? "Resume model calls…" : "Stop all model calls…"}
          </Button>
        </AdminOnly>
      </div>
      <Confirm
        open={asking}
        onClose={() => setAsking(false)}
        title={on ? "Resume model calls?" : "Stop all model calls?"}
        confirm={on ? "Resume model calls" : "Stop model calls"}
        destructive={!on}
        onConfirm={async () => {
          const r = await postJson<{ kill_switch: boolean }>("/admin/kill", { on: !on });
          onChange(r.kill_switch);
          reload(); // the shell banner
        }}
      >
        <p className="text-sm">{on ? "Runs continue from their next model call, within their budgets." : "Every running run pauses at its next model call. No data is lost."}</p>
      </Confirm>
    </section>
  );
}
