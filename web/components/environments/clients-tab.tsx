"use client";

import { TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";

import { useSession } from "@/components/auth/session";
import { ActionButton } from "@/components/environments/action-button";
import { useEnv } from "@/components/environments/env-context";
import { ConfirmContext, Panel } from "@/components/environments/tabs";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { api, postJson, type CustomerIndexes } from "@/lib/api";
import { roleLabels } from "@/lib/environments";

const SELECT = "h-9 rounded-md border border-line-strong bg-surface-solid px-2 text-sm";

/** Shared (MSSP) only: the index naming convention and, per customer, its allowlist and its HFs. */
export function ClientsTab() {
  const { env, customers, reload } = useEnv();
  const { isAdmin } = useSession();
  const id = useId();
  const [pattern, setPattern] = useState(env.index_pattern ?? "cus_<client>_*");
  const [adding, setAdding] = useState("");
  const [removing, setRemoving] = useState<string | null>(null);
  const nameOf = (c: string) => customers.find((x) => x.id === c)?.name ?? c;
  const unassigned = env.nodes.filter((n) => (n.roles.includes("heavy_forwarder") || n.roles.includes("deployment_server")) && !n.customer_id);
  const example = env.customers[0] ?? "globex";
  const free = customers.filter((c) => !env.customers.includes(c.id));

  return (
    <div className="grid gap-4">
      {unassigned.length > 0 && (
        <div role="region" aria-label="Unassigned nodes" className="grid gap-1 rounded-md border border-warn bg-warn-bg p-3 text-sm">
          <p className="flex items-center gap-1 font-semibold">
            <TriangleAlert aria-hidden className="h-4 w-4 text-warn" /> Every HF and DS here belongs to exactly one customer.
          </p>
          <ul>
            {unassigned.map((n) => (
              <li key={n.id}>Assign {n.host} to a customer (Edit on the Connection tab).</li>
            ))}
          </ul>
        </div>
      )}
      <Panel title="Index naming convention">
        <div className="grid gap-1">
          <Label htmlFor={`${id}-pattern`}>Index pattern</Label>
          <Input id={`${id}-pattern`} value={pattern} readOnly={!isAdmin} onChange={(e) => setPattern(e.target.value)} autoComplete="off" spellCheck={false} maxLength={200} className="max-w-md font-mono" aria-describedby={`${id}-pattern-hint`} />
          <p id={`${id}-pattern-hint`} className="text-[13px] text-subtle">
            <span className="font-mono">&lt;client&gt;</span> is replaced by each customer&apos;s slug. Example: {nameOf(example)} → <span className="font-mono">{pattern.replaceAll("<client>", example)}</span>
          </p>
        </div>
        <ActionButton
          className="w-fit"
          disabled={pattern === (env.index_pattern ?? "")}
          busyLabel="Saving…"
          run={async () => (await postJson(`/environments/${env.id}`, { index_pattern: pattern, expected_version: env.version }, "PUT"), await reload())}
        >
          Save pattern
        </ActionButton>
      </Panel>
      {env.customers.length === 0 && <p className="text-sm text-muted">No customers on {env.name} yet.</p>}
      {env.customers.map((c) => (
        <CustomerIndexesPanel key={c} customer={c} name={nameOf(c)} onRemove={() => setRemoving(c)} />
      ))}
      {isAdmin && free.length > 0 && (
        <Panel title="Add a customer to this environment">
          <div className="flex flex-wrap items-end gap-2">
            <div className="grid gap-1">
              <Label htmlFor={`${id}-add`}>Customer</Label>
              <select id={`${id}-add`} value={adding} onChange={(e) => setAdding(e.target.value)} className={SELECT}>
                <option value="">Choose a customer</option>
                {free.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </div>
            <ActionButton disabled={!adding} busyLabel="Adding…" run={async () => (await postJson(`/environments/${env.id}/customers/${adding}`, { exceptions: [] }, "PUT"), setAdding(""), await reload())}>
              Add customer
            </ActionButton>
          </div>
        </Panel>
      )}
      <Confirm
        open={removing !== null}
        onClose={() => setRemoving(null)}
        title={`Remove ${removing ? nameOf(removing) : ""} from ${env.name}?`}
        confirm="Remove customer"
        destructive
        onConfirm={async () => {
          await api(`/environments/${env.id}/customers/${removing}`, { method: "DELETE" });
          await reload();
        }}
      >
        <ConfirmContext />
        <p className="text-sm">Their index allowlist and exceptions on {env.name} are deleted. Nothing in Splunk changes.</p>
      </Confirm>
    </div>
  );
}

function CustomerIndexesPanel({ customer, name, onRemove }: { customer: string; name: string; onRemove: () => void }) {
  const { env, reload } = useEnv();
  const { isAdmin } = useSession();
  const id = useId();
  const [data, setData] = useState<CustomerIndexes | null>(null);
  const [exceptions, setExceptions] = useState("");
  const [error, setError] = useState<string | Error>("");
  const [saved, setSaved] = useState("");

  const load = useCallback(() => {
    api<CustomerIndexes>(`/environments/${env.id}/indexes?customer=${customer}`).then((d) => (setData(d), setExceptions(d.exceptions.join(", ")), setError("")), setError);
  }, [env.id, customer]);
  useEffect(load, [load]);

  const nodes = env.nodes.filter((n) => n.customer_id === customer);
  const list = exceptions
    .split(/[\s,]+/)
    .map((x) => x.trim())
    .filter(Boolean);

  return (
    <Panel
      title={name}
      action={
        isAdmin && (
          <Button size="sm" variant="outline" onClick={onRemove}>
            Remove…<span className="sr-only"> {name} from {env.name}</span>
          </Button>
        )
      }
    >
      {error ? (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      ) : !data ? (
        <p aria-busy="true" className="text-sm text-muted">
          Loading…
        </p>
      ) : (
        <>
          <div className="grid gap-1 text-sm">
            <span className="font-medium">Index allowlist</span>
            <ul className="flex flex-wrap gap-1" aria-label={`Index allowlist for ${name}`}>
              {data.allowlist.map((i) => (
                <li key={i} className="rounded-full bg-surface-2 px-2 font-mono text-[13px]">
                  {i}
                </li>
              ))}
            </ul>
          </div>
          <div className="grid gap-1">
            <Label htmlFor={`${id}-exc`}>Exceptions (extra indexes, comma separated)</Label>
            <Input id={`${id}-exc`} value={exceptions} readOnly={!isAdmin} onChange={(e) => (setExceptions(e.target.value), setSaved(""))} autoComplete="off" spellCheck={false} maxLength={2000} className="max-w-xl font-mono" />
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <ActionButton
              size="sm"
              disabled={list.join(",") === data.exceptions.join(",")}
              busyLabel="Saving…"
              run={async () => {
                await postJson(`/environments/${env.id}/customers/${customer}`, { exceptions: list }, "PUT");
                load();
                setSaved("Saved.");
                await reload();
              }}
            >
              Save exceptions<span className="sr-only"> for {name}</span>
            </ActionButton>
            <p role="status" className="text-sm text-good empty:hidden">
              {saved}
            </p>
          </div>
        </>
      )}
      <div className="grid gap-1 text-sm">
        <span className="font-medium">Heavy forwarders and deployment servers</span>
        {nodes.length === 0 ? (
          <span className="text-muted">None assigned.</span>
        ) : (
          <ul className="grid gap-0.5">
            {nodes.map((n) => (
              <li key={n.id}>
                <span className="font-mono">{n.host}</span> <span className="text-muted">({roleLabels(n).map((r) => r.label).join(", ")})</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Panel>
  );
}
