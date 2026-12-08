"use client";

import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useId, useState } from "react";

import { FormError } from "@/components/auth/fields";
import { useSession } from "@/components/auth/session";
import { ActionButton } from "@/components/environments/action-button";
import { useEnv } from "@/components/environments/env-context";
import { ConfirmContext, Panel } from "@/components/environments/tabs";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { CopyButton } from "@/components/ui/copy-button";
import { Dialog } from "@/components/ui/dialog";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, postJson, type Credential, type CredentialKind, type EnvNode } from "@/lib/api";
import { when } from "@/lib/utils";

const KIND: Record<CredentialKind, { word: string; use: string }> = {
  search_token: { word: "Read token", use: "Searches, tests and discovery (parsemaxxing_read)" },
  deploy_token: { word: "Deploy token", use: "Managed delivery (parsemaxxing_deploy)" },
};

/** Every token for this environment, without ever showing a value (write-only). */
export function CredentialsTab() {
  const { env, reload: reloadEnv } = useEnv();
  const { isAdmin } = useSession();
  const [creds, setCreds] = useState<Credential[] | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [replacing, setReplacing] = useState<{ node: EnvNode; kind: CredentialKind } | null>(null);
  const [revoking, setRevoking] = useState<{ node: EnvNode; kind: CredentialKind } | null>(null);

  const load = useCallback(() => {
    api<{ credentials: Credential[] }>(`/environments/${env.id}/credentials`).then((r) => (setCreds(r.credentials), setError("")), setError);
  }, [env.id]);
  useEffect(load, [load]);

  return (
    <div className="grid gap-4">
      <Panel title="Credentials">
        <p className="text-sm text-muted">Stored in the vault for {env.name} only and never shown again. Each is used only with its own node.</p>
        {!env.connected && <p className="text-sm">No connection: this environment is handoff only, so Parsemaxxing holds no tokens for it.</p>}
        {error ? (
          <p role="alert" className="text-sm text-bad">
            <ErrorText error={error} />
          </p>
        ) : creds === null ? (
          <p aria-busy="true" className="text-sm text-muted">
            Loading…
          </p>
        ) : env.connected && env.nodes.length === 0 ? (
          <p className="text-sm text-muted">No nodes yet. Credentials belong to nodes: add them on the Connection tab.</p>
        ) : (
          env.connected && (
            <Table aria-label={`Credentials of ${env.name}`}>
              <THead>
                <Tr>
                  <Th scope="col">Node</Th>
                  <Th scope="col">Kind</Th>
                  <Th scope="col">Used for</Th>
                  <Th scope="col">Status</Th>
                  <Th scope="col">Expires</Th>
                  <Th scope="col">Last verified</Th>
                  {isAdmin && <Th scope="col">Actions</Th>}
                </Tr>
              </THead>
              <TBody>
                {env.nodes.flatMap((n) =>
                  (Object.keys(KIND) as CredentialKind[]).map((k) => {
                    const c = creds.find((x) => x.node_id === n.id && x.kind === k);
                    const name = `${KIND[k].word.toLowerCase()} for ${n.host}`;
                    return (
                      <Tr key={`${n.id}-${k}`}>
                        <Td className="font-mono break-all">{n.host}</Td>
                        <Th scope="row" className="font-normal text-fg">
                          {KIND[k].word}
                        </Th>
                        <Td className="text-muted">{KIND[k].use}</Td>
                        <Td>{c?.set ? <>Set{c.updated_at && <>, updated {when(c.updated_at)}</>}</> : "Not set"}</Td>
                        <Td>
                          <Expiry c={c} />
                        </Td>
                        <Td>{c?.set ? when(c.last_verified_at) : ""}</Td>
                        {isAdmin && n.virtual && (
                          <Td>
                            <Link href="/settings/sandbox" className="text-sm underline underline-offset-2">
                              Change on Settings, Sandbox Splunk<span className="sr-only">: {name}</span>
                            </Link>
                          </Td>
                        )}
                        {isAdmin && !n.virtual && (
                          <Td>
                            <span className="flex flex-wrap gap-2">
                              <Button size="sm" variant="outline" onClick={() => setReplacing({ node: n, kind: k })}>
                                {c?.set ? "Replace…" : "Set…"}
                                <span className="sr-only"> {name}</span>
                              </Button>
                              {c?.set && (
                                <>
                                  <ActionButton size="sm" variant="outline" busyLabel="Testing…" run={async () => (await postJson(`/environments/${env.id}/nodes/${n.id}/test`, {}), load(), await reloadEnv())}>
                                    Test<span className="sr-only"> {name}</span>
                                  </ActionButton>
                                  <Button size="sm" variant="outline" onClick={() => setRevoking({ node: n, kind: k })}>
                                    Revoke…<span className="sr-only"> {name}</span>
                                  </Button>
                                </>
                              )}
                            </span>
                          </Td>
                        )}
                      </Tr>
                    );
                  }),
                )}
              </TBody>
            </Table>
          )
        )}
        <p className="text-[13px] text-muted">Relay keys, relay Splunk logins, CA bundles and webhook tokens: Planned (Phases 18 and 22).</p>
      </Panel>
      {env.connected && <RoleScript envId={env.id} shared={env.model === "msp_shared"} />}
      {replacing && <ReplaceDialog envId={env.id} envName={env.name} target={replacing} onClose={() => setReplacing(null)} onSaved={load} />}
      <Confirm
        open={revoking !== null}
        onClose={() => setRevoking(null)}
        title={`Revoke the ${revoking ? KIND[revoking.kind].word.toLowerCase() : ""} for ${revoking?.node.host ?? ""}?`}
        confirm="Revoke"
        destructive
        onConfirm={async () => {
          await api(`/environments/${env.id}/nodes/${revoking!.node.id}/credentials/${revoking!.kind}`, { method: "DELETE" });
          load();
        }}
      >
        <ConfirmContext />
        <p className="text-sm">Deletes it from the vault for {env.name}. Tests and runs that need it stop working at once. Revoke the token in Splunk too.</p>
      </Confirm>
    </div>
  );
}

function Expiry({ c }: { c: Credential | undefined }) {
  if (!c?.set || c.days_left === null) return <span className="text-muted">{c?.set ? "No expiry read" : ""}</span>;
  const tone = c.days_left <= 3 ? "text-bad" : c.days_left <= 14 ? "text-warn" : "";
  return (
    <span className={`inline-flex items-center gap-1 ${tone}`}>
      {tone && <TriangleAlert aria-hidden className="h-4 w-4" />}
      {c.days_left < 0 ? "Expired" : `${c.days_left} ${c.days_left === 1 ? "day" : "days"} left`}
    </span>
  );
}

/** Replace a token: the input starts empty, the value goes to the engine once and leaves state. */
function ReplaceDialog({ envId, envName, target, onClose, onSaved }: { envId: string; envName: string; target: { node: EnvNode; kind: CredentialKind }; onClose: () => void; onSaved: () => void }) {
  const id = useId();
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const word = KIND[target.kind].word;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!value) return setError("Enter the new token.");
    setBusy(true);
    setError("");
    try {
      await postJson(`/environments/${envId}/nodes/${target.node.id}/credentials/${target.kind}`, { value }, "PUT");
      setValue("");
      onSaved();
      onClose();
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onClose={() => (setValue(""), onClose())} title={`${word} for ${target.node.host}`} description={`Environment ${envName}. The value is stored in the vault and never shown again.`}>
      <form onSubmit={submit} noValidate className="grid gap-4">
        <div className="grid gap-1">
          <Label htmlFor={`${id}-value`}>New {word.toLowerCase()}</Label>
          <Input id={`${id}-value`} type="password" value={value} onChange={(e) => setValue(e.target.value)} autoComplete="off" spellCheck={false} maxLength={8192} aria-describedby={`${id}-hint`} />
          <p id={`${id}-hint`} className="text-[13px] text-subtle">
            Enter a new value to replace it. Paste works.
          </p>
        </div>
        <FormError error={error} />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={() => (setValue(""), onClose())}>
            Cancel
          </Button>
          <Button type="submit" disabled={busy}>
            Save {word.toLowerCase()}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** The script a Splunk admin runs to create the roles; Parsemaxxing never creates roles in production. */
function RoleScript({ envId, shared }: { envId: string; shared: boolean }) {
  const id = useId();
  const [deploy, setDeploy] = useState(false);
  const [typed, setTyped] = useState("");
  const [indexes, setIndexes] = useState(""); // applied with "Update the script"
  const [script, setScript] = useState<{ script: string; warning?: string | null } | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const q = new URLSearchParams({ deploy: String(deploy) });
    if (!shared && indexes) q.set("indexes", indexes);
    api<{ script: string; warning?: string | null }>(`/environments/${envId}/role-script?${q}`).then((r) => (setScript(r), setError("")), setError);
  }, [open, deploy, envId, shared, indexes]);

  return (
    <Panel title="Splunk roles">
      <p className="text-sm text-muted">A Splunk admin runs this script to create parsemaxxing_read (and parsemaxxing_deploy). Parsemaxxing never creates roles in production. Passwords are asked for when it runs.</p>
      <Button variant="outline" className="w-fit" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "Hide the Splunk role script" : "Show the Splunk role script"}
      </Button>
      {open && (
        <>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={deploy} onChange={(e) => setDeploy(e.target.checked)} className="h-4 w-4 accent-[var(--focus)]" />
            Include parsemaxxing_deploy (managed delivery)
          </label>
          {shared ? (
            <p className="text-sm text-muted">The read role may search each customer&apos;s index allowlist (Clients and indexes tab) and _internal.</p>
          ) : (
            <form
              className="flex flex-wrap items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                setIndexes(
                  typed
                    .split(/[\s,]+/)
                    .filter(Boolean)
                    .join(","),
                );
              }}
            >
              <div className="grid gap-1">
                <Label htmlFor={`${id}-indexes`}>Indexes this account may search</Label>
                <Input id={`${id}-indexes`} value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="fw_main, proxy_*" autoComplete="off" spellCheck={false} maxLength={2000} className="w-96 max-w-full font-mono" aria-describedby={`${id}-indexes-hint`} />
                <p id={`${id}-indexes-hint`} className="text-[13px] text-subtle">
                  Comma separated. _internal is always included.
                </p>
              </div>
              <Button type="submit" variant="outline">
                Update the script
              </Button>
            </form>
          )}
          {error ? (
            <p role="alert" className="text-sm text-bad">
              <ErrorText error={error} />
            </p>
          ) : script === null ? (
            <p aria-busy="true" className="text-sm text-muted">
              Loading…
            </p>
          ) : (
            <>
              {script.warning && (
                <p className="flex items-start gap-1 text-sm text-warn">
                  <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>
                    <span className="font-semibold">Warning:</span> {script.warning}
                  </span>
                </p>
              )}
              <pre role="region" aria-label="Splunk role script" tabIndex={0} className="max-h-96 overflow-auto rounded-md bg-surface-2 p-3 font-mono text-[13px] whitespace-pre">
                {script.script}
              </pre>
              <CopyButton text={script.script} failed="Select the script and copy it." />
            </>
          )}
        </>
      )}
    </Panel>
  );
}
