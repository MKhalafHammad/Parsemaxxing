"use client";

import { TriangleAlert } from "lucide-react";
import { useId, useState } from "react";

import { FormError } from "@/components/auth/fields";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";
import { postJson, type EnvDetail, type ProposedNode } from "@/lib/api";
import { roleLabels } from "@/lib/environments";

/** Entry search head URL and read token, then the nodes code found, each with a tick. Nothing is
 * added unticked; the token stays in this component's state until it is stored with the nodes. */
// topology.py names the entry node "this node"; deployment server clients are only what the
// DS reports about them.
const sources = (p: ProposedNode) => p.source.split(", ");
const isEntry = (p: ProposedNode) => sources(p).includes("this node");
const unverified = (p: ProposedNode) => sources(p).includes("deployment server clients") && !isEntry(p);

export function DiscoverPanel({ env, onConfirmed }: { env: EnvDetail; onConfirmed: (added: number) => void }) {
  const id = useId();
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [verify, setVerify] = useState(true);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const [proposals, setProposals] = useState<ProposedNode[] | null>(null);
  const [ticked, setTicked] = useState<Set<number>>(new Set());
  const known = new Set(env.nodes.map((n) => n.host));

  async function discover(e: React.FormEvent) {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (!/^https:\/\/[^\s/?#@]+(:\d{1,5})?\/?$/.test(url.trim())) errs.url = "Enter the management URL with https:// and the port, for example https://sh1.globex.example.com:8089.";
    if (!token) errs.token = "Enter the parsemaxxing_read token.";
    setErrors(errs);
    if (Object.keys(errs).length) return;
    setBusy(true);
    setError("");
    try {
      const r = await postJson<{ proposals: ProposedNode[] }>(`/environments/${env.id}/discover`, { url: url.trim(), token, verify_tls: verify });
      setProposals(r.proposals);
      setTicked(new Set());
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    // appsec P17-H1: the admin's TLS choice applies to the entry node only; the engine gives the
    // token to the entry node only (entry_url says which one).
    const nodes = (proposals ?? []).filter((_, i) => ticked.has(i)).map((p) => ({ host: p.host, management_url: p.management_url, roles: p.roles, verify_tls: isEntry(p) ? verify : true }));
    setBusy(true);
    setError("");
    try {
      await postJson(`/environments/${env.id}/discover/confirm`, { entry_url: url.trim(), nodes, token });
      setToken("");
      setProposals(null);
      onConfirmed(nodes.length);
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  if (proposals) {
    return (
      <div className="grid gap-3">
        <p className="text-sm">
          Code found {proposals.length} {proposals.length === 1 ? "node" : "nodes"}. Tick each node to add to {env.name}; nothing is added without a tick.
        </p>
        <p className="text-sm text-muted">
          Only the entry node ({proposals.find(isEntry)?.host ?? "the search head you entered"}) gets this read token
          {verify ? "" : " and has TLS verification off"}. The other nodes verify TLS and show &quot;Not set&quot; on the Credentials tab until you set their own tokens.
        </p>
        <fieldset className="grid gap-2">
          <legend className="sr-only">Nodes found</legend>
          {proposals.map((p, i) => {
            const already = known.has(p.host);
            return (
              <label key={`${p.host}-${i}`} className="flex items-start gap-2 rounded-md border border-line p-2 text-sm">
                <input
                  type="checkbox"
                  disabled={already}
                  checked={ticked.has(i)}
                  onChange={(e) =>
                    setTicked((s) => {
                      const n = new Set(s);
                      if (e.target.checked) n.add(i);
                      else n.delete(i);
                      return n;
                    })
                  }
                  className="mt-0.5 h-4 w-4 accent-[var(--focus)]"
                />
                <span className="grid gap-0.5">
                  <span className="font-mono break-all">{p.host}</span>
                  <span>{roleLabels({ roles: p.roles, serves: [] }).map((r) => r.label).join(", ")}</span>
                  <span className="text-[13px] text-muted">
                    Found through: {p.source}
                    {already && " · Already in this environment"}
                  </span>
                  {unverified(p) && (
                    <span className="flex items-center gap-1 text-[13px] text-warn">
                      <TriangleAlert aria-hidden className="h-3.5 w-3.5" /> Reported by the node, not verified
                    </span>
                  )}
                </span>
              </label>
            );
          })}
        </fieldset>
        <FormError error={error} />
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" onClick={() => setProposals(null)}>
            Back
          </Button>
          <Button type="button" disabled={busy || ticked.size === 0} onClick={confirm}>
            {busy ? "Adding…" : `Add ${ticked.size} ${ticked.size === 1 ? "node" : "nodes"}`}
          </Button>
        </div>
      </div>
    );
  }

  return (
    <form onSubmit={discover} noValidate className="grid gap-3">
      <div className="grid gap-1">
        <Label htmlFor={`${id}-url`}>Search head URL</Label>
        <Input
          id={`${id}-url`}
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://sh1.example.com:8089"
          autoComplete="off"
          spellCheck={false}
          maxLength={2083}
          aria-describedby={`${id}-url-hint${errors.url ? ` ${id}-url-error` : ""}`}
          aria-invalid={errors.url ? true : undefined}
          className="max-w-xl"
        />
        <p id={`${id}-url-hint`} className="text-[13px] text-subtle">
          One search head (or the standalone). Parsemaxxing finds the rest.
        </p>
        {errors.url && (
          <p id={`${id}-url-error`} className="text-sm text-bad">
            {errors.url}
          </p>
        )}
      </div>
      <div className="grid gap-1">
        <Label htmlFor={`${id}-token`}>Read token (parsemaxxing_read)</Label>
        <Input
          id={`${id}-token`}
          type="password"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          autoComplete="off"
          spellCheck={false}
          maxLength={8192}
          aria-describedby={`${id}-token-hint${errors.token ? ` ${id}-token-error` : ""}`}
          aria-invalid={errors.token ? true : undefined}
          className="max-w-xl"
        />
        <p id={`${id}-token-hint`} className="text-[13px] text-subtle">
          Write-only. Stored in the vault for {env.name} only when you add the nodes it finds. The Credentials tab has the Splunk role script.
        </p>
        {errors.token && (
          <p id={`${id}-token-error`} className="text-sm text-bad">
            {errors.token}
          </p>
        )}
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={verify} onChange={(e) => setVerify(e.target.checked)} className="h-4 w-4 accent-[var(--focus)]" />
        Verify TLS certificates
      </label>
      {!verify && (
        <p className="flex items-start gap-1 text-sm text-warn">
          <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            <span className="font-semibold">Warning:</span> without verification anyone on the network path can read the token. The change is audited and shown on every node it applies to.
          </span>
        </p>
      )}
      <FormError error={error} />
      <Button type="submit" disabled={busy} className="w-fit">
        {busy ? "Discovering…" : "Discover nodes"}
      </Button>
    </form>
  );
}
