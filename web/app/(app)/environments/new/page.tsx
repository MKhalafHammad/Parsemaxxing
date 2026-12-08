"use client";

import { Circle, CircleCheck, CircleDot } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useId, useState } from "react";

import { FormError } from "@/components/auth/fields";
import { useSession } from "@/components/auth/session";
import { CheckBadge, EnvBand } from "@/components/environments/badges";
import { ClientsTab } from "@/components/environments/clients-tab";
import { CustomerDialog } from "@/components/environments/customer-dialog";
import { DiscoverPanel } from "@/components/environments/discover";
import { EnvContext, useEnv, type EnvState } from "@/components/environments/env-context";
import { NodeDialog } from "@/components/environments/node-dialog";
import { Problems } from "@/components/environments/tabs";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { api, postJson, type Customer, type DeliveryMode, type EnvDetail, type EnvKind, type EnvModel, type Environment } from "@/lib/api";
import { ENV_ID, KIND_WORD, MODEL_WORD, RESERVED, roleLabels } from "@/lib/environments";
import { cn } from "@/lib/utils";

// docs/ux/flows.md F3 and screens-environments.md "Add-environment wizard". The environment is
// created when step 2 is done; from then on the URL (?setup=&step=) resumes the wizard on reload.
type StepId = "type" | "connect" | "nodes" | "clients" | "tests" | "done";
type Draft = { name: string; kind: EnvKind; model: EnvModel; customer_id: string; customers: string[]; index_pattern: string; sandbox_id: string; connected: boolean; delivery_mode: DeliveryMode };
const EMPTY: Draft = { name: "", kind: "production", model: "dedicated", customer_id: "", customers: [], index_pattern: "cus_<client>_*", sandbox_id: "", connected: true, delivery_mode: "handoff" };
const SELECT = "h-9 w-full max-w-md rounded-md border border-line-strong bg-surface-solid px-2 text-sm";

function steps(d: Draft): { id: StepId; label: string }[] {
  return [
    { id: "type", label: "Type and customer" },
    { id: "connect", label: "How Parsemaxxing connects" },
    { id: "nodes", label: d.connected ? "Entry search head and nodes" : "Enter topology and versions" },
    ...(d.kind === "production" && d.model === "msp_shared" ? [{ id: "clients" as const, label: "Clients and indexes" }] : []),
    { id: "tests", label: d.connected ? "Run all tests" : "Review" },
    { id: "done", label: "Done" },
  ];
}

const fromEnv = (e: Environment): Draft => ({
  name: e.name,
  kind: e.kind,
  model: e.model ?? "dedicated",
  customer_id: e.customer_id ?? "",
  customers: e.customers,
  index_pattern: e.index_pattern ?? EMPTY.index_pattern,
  sandbox_id: e.sandbox_id ?? "",
  connected: e.connected,
  delivery_mode: e.delivery_mode,
});

export default function AddEnvironment() {
  const router = useRouter();
  const { isAdmin } = useSession();
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [step, setStep] = useState<StepId>("type");
  const [created, setCreated] = useState<EnvDetail | null>(null);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [sandboxes, setSandboxes] = useState<Environment[]>([]);
  const [cloneFrom, setCloneFrom] = useState("");
  const [error, setError] = useState<string | Error>("");
  const [ready, setReady] = useState(false);

  const reloadCreated = useCallback(async () => {
    if (!created) return;
    setCreated(await api<EnvDetail>(`/environments/${created.id}`));
  }, [created]);

  // Mounted only on the client (the shell waits for /auth/me), so the URL can seed the state.
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    // `setup`, not `env`: `env` is the context switcher's filter and never opens an environment here.
    const resume = q.get("setup") ?? "";
    const clone = q.get("clone_from") ?? "";
    Promise.all([api<{ environments: Environment[] }>("/environments"), api<{ customers: Customer[] }>("/customers")])
      .then(async ([e, c]) => {
        setSandboxes(e.environments.filter((x) => x.kind === "sandbox"));
        setCustomers(c.customers);
        if (ENV_ID.test(resume)) {
          const d = await api<EnvDetail>(`/environments/${resume}`);
          // Set up already: every node test passed. Its own tabs edit it, not the wizard.
          if (d.connected && d.nodes.length > 0 && d.nodes.every((n) => n.last_check?.ok)) return router.replace(`/environments/${d.id}/overview`);
          setCreated(d);
          setDraft(fromEnv(d));
          const asked = q.get("step") as StepId | null;
          setStep(asked && steps(fromEnv(d)).some((s) => s.id === asked) ? asked : "nodes");
        } else if (ENV_ID.test(clone)) {
          // Non-secret values only; nodes and credentials are never copied.
          const src = e.environments.find((x) => x.id === clone);
          if (src) setDraft({ ...fromEnv(src), name: "" });
          setCloneFrom(clone);
        }
        setReady(true);
      })
      .catch(setError);
  }, [router]);

  useEffect(() => {
    if (ready) document.getElementById("step-title")?.focus({ preventScroll: true });
  }, [step, ready]);

  const go = (s: StepId, env = created) => {
    setStep(s);
    if (env) window.history.replaceState(null, "", `/environments/new?setup=${env.id}&step=${s}`);
  };
  const list = steps(draft);
  const at = list.findIndex((s) => s.id === step);
  const next = (env = created) => go(list[at + 1]!.id, env);
  const back = () => go(list[Math.max(0, at - 1)]!.id);

  if (!isAdmin)
    return (
      <div className="grid gap-2">
        <h1 className="text-xl font-semibold">Add environment</h1>
        <p className="text-sm text-muted">Adding an environment is for admins. Ask an admin to add it.</p>
      </div>
    );
  if (error)
    return (
      <p role="alert" className="text-sm text-bad">
        <ErrorText error={error} />
      </p>
    );
  if (!ready)
    return (
      <p aria-busy="true" className="text-sm text-muted">
        Loading…
      </p>
    );

  const customerName = draft.model === "msp_shared" ? `${draft.customers.length} ${draft.customers.length === 1 ? "customer" : "customers"}` : (customers.find((c) => c.id === draft.customer_id)?.name ?? "");
  const creating = [draft.name || "(no name yet)", draft.kind === "production" ? customerName : "", KIND_WORD[draft.kind], draft.kind === "production" ? MODEL_WORD[draft.model] : ""].filter(Boolean).join(" · ");
  const label = list[at]!.label;
  const envState: EnvState | null = created ? { env: created, customers, reload: reloadCreated, cim: null, setCim: () => {}, reloadCim: async () => {} } : null; // the wizard shows no CIM tab

  return (
    <div className="grid gap-6">
      <div>
        <h1 className="text-xl font-semibold">Add environment</h1>
        <p className="text-sm text-muted">One Splunk Enterprise deployment, step by step. Once step 2 is done you can leave and come back: the wizard resumes where you were.</p>
      </div>
      {cloneFrom && (
        <p role="status" className="glass p-3 text-sm">
          Copied non-secret values from <span className="font-mono">{cloneFrom}</span>. Nodes, credentials, relay keys and CA bundles are never copied. Enter and test them for the new environment.
        </p>
      )}
      <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
        <nav aria-label="Wizard steps" className="glass p-3">
          <ol className="grid gap-1">
            {list.map((s, i) => {
              const current = i === at;
              const state = current ? "Current" : i < at ? "Done" : "Not started";
              const Icon = current ? CircleDot : i < at ? CircleCheck : Circle;
              return (
                <li key={s.id} aria-current={current ? "step" : undefined} className={cn("flex items-center gap-2 rounded-md px-2 py-1", current && "bg-surface-2 font-semibold")}>
                  <Icon aria-hidden className={cn("h-4 w-4 shrink-0", i < at ? "text-good" : current ? "text-run" : "text-muted")} />
                  <span className="min-w-0">
                    <span className="block text-sm">
                      {i + 1} {s.label}
                    </span>
                    <span className="block text-[12px] text-muted">{state}</span>
                  </span>
                </li>
              );
            })}
          </ol>
        </nav>

        <section aria-labelledby="step-title" className="glass grid content-start gap-4 p-4">
          <h2 id="step-title" tabIndex={-1} className="text-lg font-semibold">
            Step {at + 1} of {list.length}: {label}
          </h2>
          {step === "type" && <TypeStep draft={draft} setDraft={setDraft} customers={customers} setCustomers={setCustomers} sandboxes={sandboxes} locked={created !== null} onContinue={() => next()} />}
          {step === "connect" && (
            <ConnectStep
              draft={draft}
              setDraft={setDraft}
              created={created}
              cloneFrom={cloneFrom}
              onBack={back}
              onCreated={(env) => {
                setCreated(env);
                next(env);
              }}
            />
          )}
          {envState && (
            <EnvContext.Provider value={envState}>
              {step === "nodes" && <NodesStep onBack={back} onContinue={() => next()} />}
              {step === "clients" && <ClientsStep onBack={back} onContinue={() => next()} />}
              {step === "tests" && <TestsStep onBack={back} onFinish={() => router.push(`/environments/${envState.env.id}/overview`)} />}
            </EnvContext.Provider>
          )}
          <div className="grid gap-1 border-t border-line pt-3">
            <EnvBand kind={draft.kind} className="w-16" />
            <p className="text-sm">Creating: {creating}</p>
          </div>
        </section>
      </div>
    </div>
  );
}

function Actions({ onBack, onContinue, continueLabel = "Continue", disabled = false, busy = false, why }: { onBack?: () => void; onContinue: () => void; continueLabel?: string; disabled?: boolean; busy?: boolean; why?: string }) {
  return (
    <div className="grid gap-2">
      {disabled && why && <p className="text-sm text-muted">{why}</p>}
      <div className="flex flex-wrap justify-end gap-2">
        {onBack && (
          <Button type="button" variant="outline" onClick={onBack}>
            Back
          </Button>
        )}
        <Button type="button" disabled={disabled || busy} onClick={onContinue}>
          {busy ? "Saving…" : continueLabel}
        </Button>
      </div>
    </div>
  );
}

function TypeStep({
  draft,
  setDraft,
  customers,
  setCustomers,
  sandboxes,
  locked,
  onContinue,
}: {
  draft: Draft;
  setDraft: (d: Draft) => void;
  customers: Customer[];
  setCustomers: (c: Customer[]) => void;
  sandboxes: Environment[];
  locked: boolean;
  onContinue: () => void;
}) {
  const id = useId();
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [adding, setAdding] = useState(false);
  const set = (p: Partial<Draft>) => setDraft({ ...draft, ...p });
  const prod = draft.kind === "production";

  function check() {
    const e: Record<string, string> = {};
    if (!ENV_ID.test(draft.name)) e.name = "Use 1 to 63 lowercase letters, digits, hyphens or underscores, starting with a letter or digit (for example globex-prod).";
    else if (RESERVED.has(draft.name)) e.name = `${draft.name} is reserved. Pick another name.`;
    if (prod && draft.model === "dedicated" && !draft.customer_id) e.customer = "Pick the customer this environment belongs to, or add one.";
    if (prod && draft.model === "msp_shared" && draft.customers.length === 0) e.customers = "Tick at least one customer.";
    if (prod && draft.model === "msp_shared" && !draft.index_pattern.includes("<client>")) e.index_pattern = "The pattern must contain <client>, for example cus_<client>_*.";
    if (prod && !draft.sandbox_id) e.sandbox = "Pick the sandbox where runs for this environment are tested.";
    setErrors(e);
    return Object.keys(e).length === 0;
  }
  const err = (k: string) =>
    errors[k] && (
      <p id={`${id}-${k}-error`} className="text-sm text-bad">
        {errors[k]}
      </p>
    );
  const described = (k: string) => ({ "aria-invalid": errors[k] ? true : undefined, "aria-describedby": errors[k] ? `${id}-${k}-error` : undefined });

  if (locked)
    return (
      <>
        <p className="text-sm">This environment is created. Change its customers, sandbox and other details on its own tabs after the wizard.</p>
        <Actions onContinue={onContinue} />
      </>
    );

  return (
    <form
      noValidate
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (check()) onContinue();
      }}
    >
      {Object.keys(errors).length > 0 && (
        <p role="alert" className="text-sm text-bad">
          Check the highlighted fields.
        </p>
      )}
      <div className="grid gap-1">
        <Label htmlFor={`${id}-name`}>Name</Label>
        <Input id={`${id}-name`} value={draft.name} onChange={(e) => set({ name: e.target.value })} onBlur={() => errors.name && check()} autoComplete="off" spellCheck={false} maxLength={63} className="max-w-md font-mono" {...described("name")} />
        {err("name")}
      </div>
      <fieldset className="grid gap-1">
        <legend className="text-sm font-medium">Kind</legend>
        {(["production", "sandbox"] as const).map((k) => (
          <label key={k} className="flex items-center gap-2 text-sm">
            <input type="radio" name={`${id}-kind`} checked={draft.kind === k} onChange={() => set({ kind: k })} className="h-4 w-4 accent-[var(--focus)]" />
            {KIND_WORD[k]}
            <span className="text-muted">{k === "production" ? "runs approved add-ons" : "a standalone Splunk where runs are tested"}</span>
          </label>
        ))}
      </fieldset>
      {prod && (
        <>
          <fieldset className="grid gap-1">
            <legend className="text-sm font-medium">Model</legend>
            {(["dedicated", "msp_shared"] as const).map((m) => (
              <label key={m} className="flex items-center gap-2 text-sm">
                <input type="radio" name={`${id}-model`} checked={draft.model === m} onChange={() => set({ model: m })} className="h-4 w-4 accent-[var(--focus)]" />
                {MODEL_WORD[m]}
                <span className="text-muted">{m === "dedicated" ? "belongs to one customer" : "serves several customers, isolated by indexes and their own HFs"}</span>
              </label>
            ))}
          </fieldset>
          {draft.model === "dedicated" ? (
            <div className="grid gap-1">
              <Label htmlFor={`${id}-customer`}>Customer</Label>
              <div className="flex flex-wrap gap-2">
                <select id={`${id}-customer`} value={draft.customer_id} onChange={(e) => set({ customer_id: e.target.value })} className={SELECT} {...described("customer")}>
                  <option value="">Choose a customer</option>
                  {customers.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <Button type="button" variant="outline" onClick={() => setAdding(true)}>
                  New customer…
                </Button>
              </div>
              {err("customer")}
            </div>
          ) : (
            <>
              <fieldset className="grid gap-1" aria-describedby={errors.customers ? `${id}-customers-error` : undefined}>
                <legend className="text-sm font-medium">Customers</legend>
                {customers.map((c) => (
                  <label key={c.id} className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={draft.customers.includes(c.id)}
                      onChange={(e) => set({ customers: e.target.checked ? [...draft.customers, c.id] : draft.customers.filter((x) => x !== c.id) })}
                      className="h-4 w-4 accent-[var(--focus)]"
                    />
                    {c.name}
                  </label>
                ))}
                <Button type="button" variant="outline" className="w-fit" onClick={() => setAdding(true)}>
                  New customer…
                </Button>
                {err("customers")}
              </fieldset>
              <div className="grid gap-1">
                <Label htmlFor={`${id}-pattern`}>Index naming convention</Label>
                <Input id={`${id}-pattern`} value={draft.index_pattern} onChange={(e) => set({ index_pattern: e.target.value })} autoComplete="off" spellCheck={false} maxLength={200} className="max-w-md font-mono" {...described("index_pattern")} />
                {err("index_pattern")}
              </div>
            </>
          )}
          <div className="grid gap-1">
            <Label htmlFor={`${id}-sandbox`}>Sandbox</Label>
            <select id={`${id}-sandbox`} value={draft.sandbox_id} onChange={(e) => set({ sandbox_id: e.target.value })} className={SELECT} {...described("sandbox")}>
              <option value="">Choose a sandbox</option>
              {sandboxes.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} (Splunk {s.splunk_version ?? "unknown"}, CIM {s.cim_version ?? "unknown"})
                </option>
              ))}
            </select>
            {err("sandbox")}
          </div>
        </>
      )}
      <Actions onContinue={() => (check() ? onContinue() : undefined)} />
      <CustomerDialog
        customer={adding ? "new" : null}
        onClose={() => setAdding(false)}
        onSaved={(c) => {
          setCustomers([...customers, c]);
          setDraft(draft.model === "msp_shared" ? { ...draft, customers: [...draft.customers, c.id] } : { ...draft, customer_id: c.id });
        }}
      />
    </form>
  );
}

function ConnectStep({ draft, setDraft, created, cloneFrom, onBack, onCreated }: { draft: Draft; setDraft: (d: Draft) => void; created: EnvDetail | null; cloneFrom: string; onBack: () => void; onCreated: (e: EnvDetail) => void }) {
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | Error>("");
  const set = (p: Partial<Draft>) => setDraft({ ...draft, ...p });
  const prod = draft.kind === "production";

  async function create() {
    if (created) return onCreated(created);
    setBusy(true);
    setError("");
    try {
      const shared = prod && draft.model === "msp_shared";
      await postJson("/environments", {
        id: draft.name,
        name: draft.name,
        kind: draft.kind,
        model: prod ? draft.model : null,
        customer_id: prod && !shared ? draft.customer_id : null,
        sandbox_id: prod ? draft.sandbox_id : null,
        delivery_mode: prod ? draft.delivery_mode : "handoff",
        connected: draft.connected,
        index_pattern: shared ? draft.index_pattern : null,
        ...(cloneFrom ? { clone_from: cloneFrom } : {}),
      });
      if (shared) for (const c of draft.customers) await postJson(`/environments/${draft.name}/customers/${c}`, { exceptions: [] }, "PUT");
      onCreated(await api<EnvDetail>(`/environments/${draft.name}`));
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-4">
      <fieldset className="grid gap-1" disabled={created !== null}>
        <legend className="text-sm font-medium">Connection</legend>
        <label className="flex items-center gap-2 text-sm">
          <input type="radio" name={`${id}-conn`} checked={draft.connected} onChange={() => set({ connected: true })} className="h-4 w-4 accent-[var(--focus)]" />
          Connected: Parsemaxxing reaches the Splunk management port with a read token
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="radio" name={`${id}-conn`} checked={!draft.connected} onChange={() => set({ connected: false })} className="h-4 w-4 accent-[var(--focus)]" />
          Handoff only: no network path; you enter the topology and versions by hand
        </label>
      </fieldset>
      {prod && (
        <fieldset className="grid gap-1" disabled={created !== null}>
          <legend className="text-sm font-medium">Delivery</legend>
          <label className="flex items-center gap-2 text-sm">
            <input type="radio" name={`${id}-delivery`} checked={draft.delivery_mode === "handoff"} onChange={() => set({ delivery_mode: "handoff" })} className="h-4 w-4 accent-[var(--focus)]" />
            Handoff: a Splunk admin installs each approved package
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="radio" name={`${id}-delivery`} checked={draft.delivery_mode === "managed"} onChange={() => set({ delivery_mode: "managed" })} className="h-4 w-4 accent-[var(--focus)]" />
            Managed: Parsemaxxing installs through the relay (relay setup is Phase 18; finish it later on the Connection tab)
          </label>
        </fieldset>
      )}
      {created && <p className="text-sm text-muted">{created.name} is created; these choices are fixed for the wizard.</p>}
      <FormError error={error} />
      <Actions onBack={created ? undefined : onBack} onContinue={create} busy={busy} continueLabel={created ? "Continue" : "Create and continue"} />
    </div>
  );
}

function NodesStep({ onBack, onContinue }: { onBack: () => void; onContinue: () => void }) {
  const { env, reload } = useEnv();
  const [adding, setAdding] = useState(false);
  const [versions, setVersions] = useState({ splunk: env.splunk_version ?? "", cim: env.cim_version ?? "" });
  const [error, setError] = useState<string | Error>("");
  const id = useId();

  async function cont() {
    setError("");
    if (!env.connected && (versions.splunk !== (env.splunk_version ?? "") || versions.cim !== (env.cim_version ?? ""))) {
      try {
        await postJson(`/environments/${env.id}`, { splunk_version: versions.splunk || null, cim_version: versions.cim || null, expected_version: env.version }, "PUT");
        await reload();
      } catch (e) {
        return setError(e as Error);
      }
    }
    onContinue();
  }

  return (
    <div className="grid gap-4">
      {env.connected && <DiscoverPanel env={env} onConfirmed={() => void reload()} />}
      <div className="grid gap-2">
        <h3 className="text-sm font-semibold">Nodes in {env.name}</h3>
        {env.nodes.length === 0 ? (
          <p className="text-sm text-muted">None yet.</p>
        ) : (
          <ul className="grid gap-1 text-sm">
            {env.nodes.map((n) => (
              <li key={n.id}>
                <span className="font-mono">{n.host}</span> <span className="text-muted">({roleLabels(n).map((r) => r.label).join(", ")})</span>
              </li>
            ))}
          </ul>
        )}
        <Button type="button" variant="outline" className="w-fit" onClick={() => setAdding(true)}>
          Add node by hand
        </Button>
      </div>
      {!env.connected && (
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="grid gap-1">
            <Label htmlFor={`${id}-splunk`}>Splunk Enterprise version</Label>
            <Input id={`${id}-splunk`} value={versions.splunk} onChange={(e) => setVersions({ ...versions, splunk: e.target.value })} placeholder="10.2.1" maxLength={32} autoComplete="off" />
          </div>
          <div className="grid gap-1">
            <Label htmlFor={`${id}-cim`}>CIM version installed</Label>
            <Input id={`${id}-cim`} value={versions.cim} onChange={(e) => setVersions({ ...versions, cim: e.target.value })} placeholder="6.3.0" maxLength={32} autoComplete="off" />
          </div>
        </div>
      )}
      {adding && <NodeDialog env={env} node={null} open onClose={() => setAdding(false)} onSaved={() => void reload()} />}
      <FormError error={error} />
      <Actions onBack={onBack} onContinue={cont} disabled={env.nodes.length === 0} why="Add at least one node to continue." />
    </div>
  );
}

function ClientsStep({ onBack, onContinue }: { onBack: () => void; onContinue: () => void }) {
  const { env } = useEnv();
  const unassigned = env.nodes.some((n) => (n.roles.includes("heavy_forwarder") || n.roles.includes("deployment_server")) && !n.customer_id);
  return (
    <div className="grid gap-4">
      <ClientsTab />
      <Actions onBack={onBack} onContinue={onContinue} disabled={unassigned} why="Assign every heavy forwarder and deployment server to a customer first." />
    </div>
  );
}

function TestsStep({ onBack, onFinish }: { onBack: () => void; onFinish: () => void }) {
  const { env, reload } = useEnv();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | Error>("");
  const passed = env.nodes.length > 0 && env.nodes.every((n) => n.last_check?.ok);

  async function run() {
    setBusy(true);
    setError("");
    try {
      await api(`/environments/${env.id}/test`, { method: "POST" });
      await reload();
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }

  if (!env.connected)
    return (
      <div className="grid gap-4">
        <p className="text-sm">No connection: nothing to test. Review what you entered.</p>
        <p className="text-sm">
          {env.nodes.length} {env.nodes.length === 1 ? "node" : "nodes"} · Splunk {env.splunk_version ?? "unknown"} · CIM {env.cim_version ?? "unknown"}
        </p>
        <Problems env={env} />
        <Actions onBack={onBack} onContinue={onFinish} continueLabel="Finish" />
      </div>
    );

  return (
    <div className="grid gap-4">
      <Button type="button" className="w-fit" disabled={busy} onClick={run}>
        {busy ? "Testing…" : `Run all tests on ${env.name}`}
      </Button>
      <FormError error={error} />
      <ul className="grid gap-2" aria-label="Test results">
        {env.nodes.map((n) => (
          <li key={n.id} className="grid gap-1 rounded-md bg-surface-2 p-2 text-sm">
            <span className="flex flex-wrap items-center gap-2">
              <span className="font-mono">{n.host}</span> <CheckBadge check={n.last_check} />
            </span>
            {n.last_check?.steps
              .filter((s) => !s.ok)
              .map((s, i) => (
                <span key={i} className="break-words">
                  {s.name}: {s.detail} {s.fix && <>Fix: {s.fix}</>}
                </span>
              ))}
          </li>
        ))}
      </ul>
      <Actions
        onBack={onBack}
        onContinue={onFinish}
        continueLabel="Finish"
        disabled={!passed}
        why={`Every node test must pass. Until then ${env.name} is not used by runs; fix what failed and run the tests again, or finish later from its Connection tab.`}
      />
      <p className="text-[13px] text-muted">
        <Link href={`/environments/${env.id}/connection`} className="underline underline-offset-2">
          Open the Connection tab of {env.name}
        </Link>
      </p>
    </div>
  );
}
