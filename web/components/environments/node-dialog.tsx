"use client";

import { TriangleAlert } from "lucide-react";
import { useId, useState } from "react";

import { FormError } from "@/components/auth/fields";
import { useEnv } from "@/components/environments/env-context";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input, Label } from "@/components/ui/input";
import { postJson, type EnvDetail, type EnvNode, type NodeRole } from "@/lib/api";
import { customerNames, ROLE_WORD, ROLES } from "@/lib/environments";

const SELECT = "h-9 w-full max-w-md rounded-md border border-line-strong bg-surface-solid px-2 text-sm";
type Serves = EnvNode["serves"][number];

/** Add or edit one node of this environment. Only this environment's customers and DS nodes are offered. */
export function NodeDialog({ env, node, open, onClose, onSaved }: { env: EnvDetail; node: EnvNode | null; open: boolean; onClose: () => void; onSaved: () => void }) {
  const id = useId();
  const { customers } = useEnv();
  const [host, setHost] = useState(node?.host ?? "");
  const [url, setUrl] = useState(node?.management_url ?? "");
  const [roles, setRoles] = useState<Set<NodeRole>>(new Set(node?.roles ?? []));
  const [serves, setServes] = useState<Set<Serves>>(new Set(node?.serves ?? []));
  const [customer, setCustomer] = useState(node?.customer_id ?? "");
  const [ds, setDs] = useState(node?.ds_node_id ?? "");
  const [verify, setVerify] = useState(node?.verify_tls ?? true);
  const [version, setVersion] = useState(node?.splunk_version ?? "");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);

  const shared = env.model === "msp_shared";
  const hf = roles.has("heavy_forwarder");
  const isDs = roles.has("deployment_server");
  const dsNodes = env.nodes.filter((n) => n.id !== node?.id && n.roles.includes("deployment_server") && n.serves.includes("heavy_forwarders"));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (!/^[A-Za-z0-9.-]{1,253}$/.test(host.trim())) errs.host = "Enter the host name, for example sh1.globex.example.com.";
    if (env.connected && !/^https:\/\/[^\s/?#@]+(:\d{1,5})?\/?$/.test(url.trim())) errs.url = "Enter the management URL with https://, for example https://sh1.globex.example.com:8089.";
    if (roles.size === 0) errs.roles = "Tick at least one role.";
    if (isDs && serves.size === 0) errs.serves = "Tick what this deployment server serves.";
    if (shared && (hf || isDs) && !customer) errs.customer = "Every heavy forwarder and deployment server here belongs to exactly one customer. Pick one.";
    setErrors(errs);
    if (Object.keys(errs).length) return;
    const body: Record<string, unknown> = {
      host: host.trim(),
      management_url: env.connected ? url.trim() : null,
      roles: ROLES.filter((r) => roles.has(r)),
      serves: isDs ? [...serves] : [],
      customer_id: shared && customer ? customer : null,
      ds_node_id: hf && ds ? ds : null,
      verify_tls: verify,
    };
    if (!env.connected) body.splunk_version = version.trim() || null; // entered by hand only without a connection
    setBusy(true);
    setError("");
    try {
      if (node) await postJson(`/environments/${env.id}/nodes/${node.id}`, { ...body, expected_version: node.version }, "PUT");
      else await postJson(`/environments/${env.id}/nodes`, body);
      onSaved();
      onClose();
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  const toggle = <T,>(set: Set<T>, v: T, on: boolean) => {
    const n = new Set(set);
    if (on) n.add(v);
    else n.delete(v);
    return n;
  };
  const err = (k: string) =>
    errors[k] && (
      <p id={`${id}-${k}-error`} className="text-sm text-bad">
        {errors[k]}
      </p>
    );

  return (
    <Dialog open={open} onClose={onClose} title={node ? `Edit ${node.host}` : `Add node to ${env.name}`} sheet>
      <form onSubmit={submit} noValidate className="grid gap-4">
        <div className="grid gap-1">
          <Label htmlFor={`${id}-host`}>Host</Label>
          <Input id={`${id}-host`} value={host} onChange={(e) => setHost(e.target.value)} autoComplete="off" spellCheck={false} maxLength={253} aria-invalid={errors.host ? true : undefined} aria-describedby={errors.host ? `${id}-host-error` : undefined} />
          {err("host")}
        </div>
        {env.connected && (
          <div className="grid gap-1">
            <Label htmlFor={`${id}-url`}>Management URL</Label>
            <Input id={`${id}-url`} value={url} onChange={(e) => setUrl(e.target.value)} autoComplete="off" spellCheck={false} maxLength={2083} aria-invalid={errors.url ? true : undefined} aria-describedby={errors.url ? `${id}-url-error` : undefined} />
            {err("url")}
          </div>
        )}
        <fieldset className="grid gap-1" aria-describedby={errors.roles ? `${id}-roles-error` : undefined}>
          <legend className="text-sm font-medium">Roles</legend>
          <div className="grid gap-1 sm:grid-cols-2">
            {ROLES.map((r) => (
              <label key={r} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={roles.has(r)} onChange={(e) => setRoles(toggle(roles, r, e.target.checked))} className="h-4 w-4 accent-[var(--focus)]" />
                {ROLE_WORD[r]}
              </label>
            ))}
          </div>
          {err("roles")}
        </fieldset>
        {isDs && (
          <fieldset className="grid gap-1" aria-describedby={errors.serves ? `${id}-serves-error` : undefined}>
            <legend className="text-sm font-medium">Serves</legend>
            {(["universal_forwarders", "heavy_forwarders"] as const).map((s) => (
              <label key={s} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={serves.has(s)} onChange={(e) => setServes(toggle(serves, s, e.target.checked))} className="h-4 w-4 accent-[var(--focus)]" />
                {s === "universal_forwarders" ? "Universal forwarders (never used for delivery)" : "Heavy forwarders"}
              </label>
            ))}
            {err("serves")}
          </fieldset>
        )}
        {shared && (hf || isDs) && (
          <div className="grid gap-1">
            <Label htmlFor={`${id}-customer`}>Customer</Label>
            <select id={`${id}-customer`} value={customer} onChange={(e) => setCustomer(e.target.value)} className={SELECT} aria-invalid={errors.customer ? true : undefined} aria-describedby={errors.customer ? `${id}-customer-error` : undefined}>
              <option value="">Choose a customer</option>
              {env.customers.map((c) => (
                <option key={c} value={c}>
                  {customerNames({ customer_id: c, customers: [] }, customers)}
                </option>
              ))}
            </select>
            {err("customer")}
          </div>
        )}
        {hf && (
          <div className="grid gap-1">
            <Label htmlFor={`${id}-ds`}>Client of a deployment server for heavy forwarders</Label>
            <select id={`${id}-ds`} value={ds} onChange={(e) => setDs(e.target.value)} className={SELECT}>
              <option value="">No: installed directly</option>
              {dsNodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.host}
                </option>
              ))}
            </select>
          </div>
        )}
        {!env.connected && (
          <div className="grid gap-1">
            <Label htmlFor={`${id}-version`}>Splunk version</Label>
            <Input id={`${id}-version`} value={version} onChange={(e) => setVersion(e.target.value)} placeholder="10.2.1" autoComplete="off" maxLength={32} className="max-w-48" />
          </div>
        )}
        {env.connected && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={verify} onChange={(e) => setVerify(e.target.checked)} className="h-4 w-4 accent-[var(--focus)]" />
            Verify TLS certificates
          </label>
        )}
        {env.connected && !verify && (
          <p className="flex items-start gap-1 text-sm text-warn">
            <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              <span className="font-semibold">Warning:</span> TLS verification off for this node. The change is audited and shown wherever the node appears.
            </span>
          </p>
        )}
        <FormError error={error} />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={busy}>
            {node ? "Save" : "Add node"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
