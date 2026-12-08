"use client";

import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useId, useState } from "react";

import { AdminOnly, useSession } from "@/components/auth/session";
import { ActionButton } from "@/components/environments/action-button";
import { CimStatusWord, InstallCim } from "@/components/environments/cim-tab";
import { CheckBadge, EnvBand, HealthBadge, KindBadge, ModelBadge } from "@/components/environments/badges";
import { useEnv } from "@/components/environments/env-context";
import { GroupForm, settingsGroups } from "@/components/settings/group-form";
import { HistoryTable } from "@/components/settings/history-table";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, postJson, type EnvDetail, type Environment, type HistoryRow, type SettingsGroupSchema } from "@/lib/api";
import { customerNames, DELIVERY_WORD, roleLabels } from "@/lib/environments";
import { SANDBOX } from "@/lib/settings-rules";
import { when } from "@/lib/utils";

export function Panel({ title, children, action }: { title: string; children: React.ReactNode; action?: React.ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="glass grid gap-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={id} className="text-base font-semibold">
          {title}
        </h2>
        {action}
      </div>
      {children}
    </section>
  );
}

/** "Run all tests" names the environment; a handoff-only environment has nothing to test. */
export function RunAllTests() {
  const { env, reload } = useEnv();
  if (!env.connected || env.nodes.some((n) => n.virtual)) return null; // lab: tested on Settings, Sandbox Splunk
  return (
    <ActionButton run={async () => (await api(`/environments/${env.id}/test`, { method: "POST" }), await reload())} busyLabel="Testing…">
      Run all tests<span className="sr-only"> on {env.name}</span>
    </ActionButton>
  );
}

/** copy.md "Confirmation dialogs": customer, environment with its colour and kind, model. */
export function ConfirmContext() {
  const { env, customers } = useEnv();
  const who = customerNames(env, customers);
  return (
    <div role="group" aria-label="Context" className="grid gap-1 rounded-md bg-surface-2 p-2">
      <EnvBand kind={env.kind} className="w-12" />
      <p className="flex flex-wrap items-center gap-2 text-sm">
        {who && <span>{who} ·</span>}
        <span className="font-mono">{env.name}</span> · <KindBadge kind={env.kind} />
        {env.model && (
          <>
            · <ModelBadge model={env.model} />
          </>
        )}
        {env.model === "msp_shared" && <span className="text-muted">shared by {env.customers.length} customers</span>}
      </p>
    </div>
  );
}

/** lab's node comes from Settings, Sandbox Splunk: it is edited and tested there, not here. */
export function VirtualNote() {
  const { env } = useEnv();
  if (!env.nodes.some((n) => n.virtual)) return null;
  return (
    <p className="text-sm">
      The connection of {env.name} is edited and tested on{" "}
      <Link href="/settings/sandbox" className="underline underline-offset-2">
        Settings, Sandbox Splunk
      </Link>
      .
    </p>
  );
}

export function Problems({ env }: { env: Environment }) {
  if (!env.problems.length) return <p className="text-sm text-muted">Nothing needs attention.</p>;
  return (
    <ul className="grid gap-1" aria-label="Needs attention">
      {env.problems.map((p, i) => (
        <li key={i} className="flex items-start gap-1 text-sm">
          <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
          <span className="break-words">{p}</span>
        </li>
      ))}
    </ul>
  );
}

export function OverviewTab() {
  const { env } = useEnv();
  return (
    <div className="grid gap-4">
      <Panel title="Health" action={<RunAllTests />}>
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <HealthBadge health={env.health} /> {env.node_count} {env.node_count === 1 ? "node" : "nodes"}
        </p>
        <Problems env={env} />
        <VirtualNote />
        {env.nodes.length > 0 && (
          <Table aria-label="Last test per node">
            <THead>
              <Tr>
                <Th scope="col">Node</Th>
                <Th scope="col">Roles</Th>
                <Th scope="col">Splunk</Th>
                <Th scope="col">Last test</Th>
              </Tr>
            </THead>
            <TBody>
              {env.nodes.map((n) => (
                <Tr key={n.id}>
                  <Th scope="row" className="font-mono font-normal break-all text-fg">
                    {n.host}
                  </Th>
                  <Td>{roleLabels(n).map((r) => r.label).join(", ")}</Td>
                  <Td>{n.splunk_version ?? "Unknown"}</Td>
                  <Td>
                    <span className="flex flex-wrap items-center gap-2">
                      {env.connected ? <CheckBadge check={n.last_check} /> : "No connection"}
                      {n.last_checked_at && <span className="text-[13px] text-muted">{when(n.last_checked_at)}</span>}
                    </span>
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        )}
      </Panel>
      <Panel title="Versions">
        <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-muted">Splunk Enterprise</dt>
          <dd>{env.splunk_version ?? "Unknown"}</dd>
          <dt className="text-muted">CIM installed</dt>
          <dd>{env.cim_version ?? "Unknown"}</dd>
          {env.kind === "production" && (
            <>
              <dt className="text-muted">Sandbox</dt>
              <dd>{env.sandbox_id ? <Link className="font-mono underline underline-offset-2" href={`/environments/${env.sandbox_id}/overview`}>{env.sandbox_id}</Link> : "None linked"}</dd>
            </>
          )}
        </dl>
        <CimLine />
      </Panel>
      {env.kind === "sandbox" && (
        <Panel title="Linked production environments">
          {env.linked.length === 0 ? (
            <p className="text-sm text-muted">No production environment is tested on this sandbox yet.</p>
          ) : (
            <ul className="grid gap-1 text-sm">
              {env.linked.map((l) => (
                <li key={l}>
                  <Link className="font-mono underline underline-offset-2" href={`/environments/${l}/overview`}>
                    {l}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      )}
      <Panel title="Coming later">
        <ul className="grid gap-1 text-sm text-muted">
          <li>What runs where (add-ons and versions per tier): Planned (Phase 17b).</li>
          <li>Recent deployments: Planned (Phase 18).</li>
          <li>Open drift signals: Planned (Phase 22).</li>
        </ul>
      </Panel>
    </div>
  );
}

export function DeploymentTab() {
  const { env } = useEnv();
  return (
    <div className="grid gap-4">
      <Panel title="Delivery">
        <p className="text-sm font-medium">{DELIVERY_WORD[env.delivery_mode]}</p>
        <p className="text-sm text-muted">
          {env.delivery_mode === "managed"
            ? "Parsemaxxing installs approved packages through the relay on the deployer and the deployment servers for heavy forwarders."
            : "Parsemaxxing prepares the package and the steps; a Splunk admin installs it and marks it delivered."}
        </p>
        <p className="text-sm">Rollout order: heavy forwarders, then search heads (fixed).</p>
        <p className="text-sm">
          Version mismatch with the sandbox: {env.version_mismatch_blocking ? "blocking" : "warning"} (change it on the Sandbox tab).
        </p>
      </Panel>
      <PlannedTab label="Targets, four-eyes approval and the relay" phase="18" />
    </div>
  );
}

const majorMinor = (v: string | null | undefined) => (v ? v.split(".").slice(0, 2).join(".") : "");

export function SandboxTab() {
  const { env, reload } = useEnv();
  const { isAdmin } = useSession();
  const id = useId();
  const [sandboxes, setSandboxes] = useState<Environment[] | null>(null);
  const [pick, setPick] = useState(env.sandbox_id ?? "");
  const [blocking, setBlocking] = useState(Boolean(env.version_mismatch_blocking));
  const [others, setOthers] = useState<number | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [saved, setSaved] = useState("");

  useEffect(() => {
    api<{ environments: Environment[] }>("/environments").then((r) => setSandboxes(r.environments.filter((e) => e.kind === "sandbox")), setError);
  }, []);
  // Only the count of other environments on the same sandbox, never their names or values.
  useEffect(() => {
    if (!env.sandbox_id) return;
    api<EnvDetail>(`/environments/${env.sandbox_id}`).then((s) => setOthers(s.linked.filter((l) => l !== env.id).length), () => setOthers(null));
  }, [env.sandbox_id, env.id]);

  const chosen = sandboxes?.find((s) => s.id === pick);
  const mismatch = chosen && env.splunk_version && chosen.splunk_version && majorMinor(chosen.splunk_version) !== majorMinor(env.splunk_version);
  const dirty = pick !== (env.sandbox_id ?? "") || blocking !== Boolean(env.version_mismatch_blocking);

  return (
    <Panel title="Sandbox">
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      <p className="text-sm">
        Every run for this environment is tested on <span className="font-mono">{env.sandbox_id ?? "its sandbox"}</span>. Testing never happens on production.
      </p>
      {others !== null && others > 0 && (
        <p className="text-sm text-muted">
          Also linked to {others} other {others === 1 ? "environment" : "environments"}.
        </p>
      )}
      <div className="grid gap-1">
        <Label htmlFor={`${id}-sandbox`}>Linked sandbox</Label>
        <select id={`${id}-sandbox`} value={pick} disabled={!isAdmin} onChange={(e) => (setPick(e.target.value), setSaved(""))} className="h-9 max-w-md rounded-md border border-line-strong bg-surface-solid px-2 text-sm">
          {!pick && <option value="">Choose a sandbox</option>}
          {(sandboxes ?? []).map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} (Splunk {s.splunk_version ?? "unknown"}, CIM {s.cim_version ?? "unknown"})
            </option>
          ))}
        </select>
      </div>
      <Table aria-label="Versions side by side">
        <THead>
          <Tr>
            <Th scope="col" />
            <Th scope="col">{env.name}</Th>
            <Th scope="col">{chosen?.name ?? "Sandbox"}</Th>
          </Tr>
        </THead>
        <TBody>
          <Tr>
            <Th scope="row">Splunk Enterprise</Th>
            <Td>{env.splunk_version ?? "Unknown"}</Td>
            <Td>{chosen?.splunk_version ?? "Unknown"}</Td>
          </Tr>
          <Tr>
            <Th scope="row">CIM</Th>
            <Td>{env.cim_version ?? "Unknown"}</Td>
            <Td>{chosen?.cim_version ?? "Unknown"}</Td>
          </Tr>
        </TBody>
      </Table>
      {mismatch && (
        <p className="flex items-start gap-1 text-sm text-warn">
          <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            <span className="font-semibold">Warning:</span> Splunk versions differ (major.minor). Runs are tested on a different version than production uses.
          </span>
        </p>
      )}
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={blocking} disabled={!isAdmin} onChange={(e) => (setBlocking(e.target.checked), setSaved(""))} className="h-4 w-4 accent-[var(--focus)]" />
        Make a version mismatch blocking (otherwise a warning)
      </label>
      <div className="flex flex-wrap items-center gap-3">
        <ActionButton
          disabled={!dirty}
          busyLabel="Saving…"
          run={async () => {
            await postJson(`/environments/${env.id}`, { sandbox_id: pick, version_mismatch_blocking: blocking, expected_version: env.version }, "PUT");
            await reload();
            setSaved("Saved.");
          }}
        >
          Save
        </ActionButton>
        <p role="status" className="text-sm text-good empty:hidden">
          {saved}
        </p>
      </div>
      <SandboxCim />
    </Panel>
  );
}

export function DataPolicyTab() {
  const { env } = useEnv();
  return (
    <div className="grid gap-4">
      <div className="glass p-4">
        <GroupForm
          group="data_policy"
          environment={env.id}
          title="Model egress"
          description={`Whether hosted providers may receive samples from runs for ${env.name}. Each row shows where its value comes from.`}
          confirmSave={(v) =>
            v.hosted_models_allowed === true
              ? { title: `Allow hosted models for ${env.name}?`, body: `Samples from runs for ${env.name} can be sent to hosted providers, unmasked until masking lands (Phase 21).`, confirm: "Allow hosted models" }
              : null
          }
        />
      </div>
      <Panel title="Real-data retention">
        <p className="text-sm text-muted">
          Set per customer on the{" "}
          <Link href="/environments/customers" className="underline underline-offset-2">
            Customers tab
          </Link>{" "}
          (0 to 30 days, default 30). No setting allows more than 30 days. Deletion is enforced from Phase 21.
        </p>
        {env.model === "msp_shared" && <p className="text-sm text-muted">Per-customer egress rows on a shared environment: Planned.</p>}
      </Panel>
    </div>
  );
}

const PAGE = 50;
export function HistoryTab() {
  const { env } = useEnv();
  const id = useId();
  const [group, setGroup] = useState("");
  const [groups, setGroups] = useState<SettingsGroupSchema[]>([]);
  const [rows, setRows] = useState<HistoryRow[] | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState<string | Error>("");

  const load = useCallback(
    (before?: number) => {
      const q = new URLSearchParams({ environment: env.id, limit: String(PAGE) });
      if (group) q.set("group", group);
      if (before) q.set("before", String(before));
      api<HistoryRow[]>(`/settings/history?${q}`).then((r) => {
        setRows((old) => (before ? [...(old ?? []), ...r] : r));
        setMore(r.length === PAGE);
        setError("");
      }, setError);
    },
    [env.id, group],
  );
  useEffect(() => load(), [load]);
  useEffect(() => {
    settingsGroups().then(setGroups, () => setGroups([]));
  }, []);

  return (
    <section aria-labelledby={`${id}-title`} className="glass overflow-hidden">
      <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3">
        <h2 id={`${id}-title`} className="text-base font-semibold">
          Settings changed for {env.name}
        </h2>
        <Label htmlFor={`${id}-group`} className="ml-auto text-muted">
          Group
        </Label>
        <select id={`${id}-group`} value={group} onChange={(e) => (setRows(null), setGroup(e.target.value))} className="h-9 rounded-md border border-line-strong bg-surface-solid px-2 text-sm">
          <option value="">All</option>
          {groups.map((g) => (
            <option key={g.group} value={g.group}>
              {g.group}
            </option>
          ))}
        </select>
      </div>
      {error ? (
        <p role="alert" className="p-4 text-sm text-bad">
          <ErrorText error={error} />
        </p>
      ) : rows === null ? (
        <p aria-busy="true" className="p-4 text-sm text-muted">
          Loading…
        </p>
      ) : rows.length === 0 ? (
        <p className="p-4 text-sm text-muted">
          {group ? "No changes in this group. " : `No settings have been changed for ${env.name} yet.`}
          {group && (
            <button type="button" className="underline underline-offset-2" onClick={() => (setRows(null), setGroup(""))}>
              Clear filters
            </button>
          )}
        </p>
      ) : (
        <HistoryTable rows={rows} label={`Settings history for ${env.name}`} />
      )}
      {more && rows && (
        <div className="p-3">
          <Button variant="outline" size="sm" onClick={() => load(rows[rows.length - 1]!.id)}>
            Load older changes
          </Button>
        </div>
      )}
    </section>
  );
}

export function DangerTab() {
  const { env } = useEnv();
  const router = useRouter();
  const [removing, setRemoving] = useState(false);
  const [typed, setTyped] = useState("");
  const id = useId();
  return (
    <div className="grid gap-4">
      <Panel title="New environment from this one">
        <p className="text-sm text-muted">Copies non-secret settings into a new environment. Nodes, credentials, relay keys and CA bundles are never copied.</p>
        <AdminOnly>
          <Button asChild variant="outline" className="w-fit">
            <Link href={`/environments/new?clone_from=${env.id}`}>New environment from this one</Link>
          </Button>
        </AdminOnly>
      </Panel>
      {env.id === SANDBOX ? (
        <p className="text-sm text-muted">The sandbox {env.name} can&apos;t be removed: Settings, Sandbox Splunk holds its connection.</p>
      ) : (
        <Panel title="Remove environment">
          <p className="text-sm text-muted">Removes nodes, credentials, relay keys and settings. Add-on versions, deployment history and the ledger are kept.</p>
          <AdminOnly>
            <Button variant="destructive" className="w-fit" onClick={() => (setTyped(""), setRemoving(true))}>
              Remove environment…
            </Button>
          </AdminOnly>
        </Panel>
      )}
      <p className="text-[13px] text-muted">Disable environment, and export or import its settings: Planned.</p>
      <Confirm
        open={removing}
        onClose={() => setRemoving(false)}
        title={`Remove ${env.name}?`}
        confirm={`Remove ${env.name}`}
        destructive
        disabled={typed !== env.name}
        onConfirm={async () => {
          await api(`/environments/${env.id}`, { method: "DELETE" });
          router.push("/environments");
        }}
      >
        <ConfirmContext />
        <p className="text-sm">Deletes its nodes, credentials, relay keys and settings. Add-on versions, deployments history and the ledger are kept.</p>
        <div className="grid gap-1">
          <Label htmlFor={`${id}-typed`}>
            Type <span className="font-mono">{env.name}</span> to confirm
          </Label>
          <Input id={`${id}-typed`} value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" spellCheck={false} />
        </div>
      </Confirm>
    </div>
  );
}

/** Overview "Versions": the CIM status word and its one line, linking to CIM and versions. */
function CimLine() {
  const { env, cim } = useEnv();
  if (!cim || cim instanceof Error) return null;
  return (
    <p className="flex flex-wrap items-center gap-2 text-sm">
      <CimStatusWord cim={cim} />
      {cim.status === "blocked" && <span>{cim.block_reason}</span>}
      <Link href={`/environments/${env.id}/cim`} className="underline underline-offset-2">
        Open CIM and versions
      </Link>
    </p>
  );
}

/** Sandbox tab: install the environment's CIM version on its sandbox when they differ. */
function SandboxCim() {
  const { env, cim } = useEnv();
  if (!cim || cim instanceof Error || !cim.sandbox || !cim.installed_version) return null;
  if (cim.sandbox.same) return <p className="text-sm">{cim.sandbox.id} runs the same CIM version.</p>;
  return (
    <p className="flex flex-wrap items-center gap-2 text-sm">
      {cim.sandbox.id} runs Splunk_SA_CIM {cim.sandbox.cim_version ?? "(unknown)"}. <InstallCim env={env} cim={cim} />
    </p>
  );
}

export function PlannedTab({ label, phase }: { label: string; phase: string }) {
  return (
    <Panel title={label}>
      <p className="text-sm text-muted">Planned (Phase {phase}).</p>
    </Panel>
  );
}
