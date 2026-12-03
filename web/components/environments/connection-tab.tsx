"use client";

import { CircleCheck, CircleX, TriangleAlert } from "lucide-react";
import { useState } from "react";

import { AdminOnly, useSession } from "@/components/auth/session";
import { ActionButton } from "@/components/environments/action-button";
import { CheckBadge } from "@/components/environments/badges";
import { DiscoverPanel } from "@/components/environments/discover";
import { useEnv } from "@/components/environments/env-context";
import { NodeDialog } from "@/components/environments/node-dialog";
import { ConfirmContext, Panel, RunAllTests, VirtualNote } from "@/components/environments/tabs";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { Dialog } from "@/components/ui/dialog";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, postJson, type EnvNode } from "@/lib/api";
import { customerNames, deliveryLine, roleLabels } from "@/lib/environments";
import { when } from "@/lib/utils";

// Words for the connectivity steps (engine environments/connectivity.py), in the order it runs them.
const STEP_WORD: Record<string, string> = {
  dns: "DNS",
  tcp: "TCP",
  tls: "TLS certificate",
  auth: "Token authentication",
  capabilities: "Capabilities",
  version: "Splunk version",
  roles: "Server roles",
  token_expiry: "Token expiry",
};

export function ConnectionTab() {
  const { env, customers, reload } = useEnv();
  const { isAdmin } = useSession();
  const [editing, setEditing] = useState<EnvNode | "new" | null>(null);
  const [removing, setRemoving] = useState<EnvNode | null>(null);
  const [detail, setDetail] = useState<EnvNode | null>(null);
  const [discovering, setDiscovering] = useState(false);
  const [said, setSaid] = useState("");
  const shared = env.model === "msp_shared";
  const lines = env.nodes.map((n) => deliveryLine(n, env.nodes)).filter((l): l is string => l !== null);
  const shownDetail = detail && env.nodes.find((n) => n.id === detail.id);
  const virtual = env.nodes.some((n) => n.virtual);

  return (
    <div className="grid gap-4">
      <Panel
        title="Nodes"
        action={
          <span className="flex flex-wrap items-start gap-2">
            <RunAllTests />
            {env.connected && !virtual && (
              <AdminOnly>
                <Button variant="outline" onClick={() => setDiscovering(true)}>
                  Re-discover
                </Button>
              </AdminOnly>
            )}
            {!virtual && (
              <AdminOnly>
                <Button variant="outline" onClick={() => setEditing("new")}>
                  Add node
                </Button>
              </AdminOnly>
            )}
          </span>
        }
      >
        <VirtualNote />
        {!env.connected && <p className="text-sm">No connection: Parsemaxxing has no network path to this environment. Topology and versions are entered by hand.</p>}
        <p role="status" className="text-sm text-good empty:hidden">
          {said}
        </p>
        {env.nodes.length === 0 ? (
          <p className="text-sm text-muted">
            {isAdmin ? (env.connected ? "No nodes yet. Re-discover from the entry search head, or add a node by hand." : "No nodes yet. Add each node by hand.") : "No nodes yet. An admin adds them."}
          </p>
        ) : (
          <Table aria-label={`Nodes of ${env.name}`}>
            <THead>
              <Tr>
                <Th scope="col">Host</Th>
                <Th scope="col">Roles</Th>
                {shared && <Th scope="col">Customer</Th>}
                <Th scope="col">Splunk</Th>
                <Th scope="col">Connection used</Th>
                <Th scope="col">Last test</Th>
                <Th scope="col">Actions</Th>
              </Tr>
            </THead>
            <TBody>
              {env.nodes.map((n) => (
                <Tr key={n.id}>
                  <Th scope="row" className="font-normal text-fg">
                    <span className="font-mono break-all">{n.host}</span>
                    {!n.verify_tls && (
                      <span className="mt-1 flex items-center gap-1 text-[13px] text-warn">
                        <TriangleAlert aria-hidden className="h-3.5 w-3.5" /> TLS verification off
                      </span>
                    )}
                  </Th>
                  <Td>
                    <ul className="flex flex-wrap gap-1">
                      {roleLabels(n).map((r) => (
                        <li key={r.label} title={r.title} className="rounded-full bg-surface-2 px-2 text-[13px]">
                          {r.label}
                          {r.title && <span className="sr-only"> ({r.title})</span>}
                        </li>
                      ))}
                    </ul>
                  </Td>
                  {shared && <Td>{n.customer_id ? customerNames({ customer_id: n.customer_id, customers: [] }, customers) : <span className="text-warn">Not assigned</span>}</Td>}
                  <Td>{n.splunk_version ?? "Unknown"}</Td>
                  <Td>{env.connected ? "REST read" : "Handoff"}</Td>
                  <Td>
                    {env.connected ? (
                      <span className="grid gap-1">
                        <CheckBadge check={n.last_check} />
                        {n.last_checked_at && <span className="text-[13px] text-muted">{when(n.last_checked_at)}</span>}
                      </span>
                    ) : (
                      "No connection"
                    )}
                  </Td>
                  <Td>
                    <span className="flex flex-wrap gap-2">
                      {env.connected && !n.virtual && (
                        <Button size="sm" variant="outline" onClick={() => setDetail(n)}>
                          Details<span className="sr-only"> for {n.host}</span>
                        </Button>
                      )}
                      {env.connected && !n.virtual && <TestNode id={env.id} node={n} onDone={reload} />}
                      {isAdmin && !n.virtual && (
                        <>
                          <Button size="sm" variant="outline" onClick={() => setEditing(n)}>
                            Edit<span className="sr-only"> {n.host}</span>
                          </Button>
                          <Button size="sm" variant="outline" onClick={() => setRemoving(n)}>
                            Remove node…<span className="sr-only"> {n.host}</span>
                          </Button>
                        </>
                      )}
                    </span>
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        )}
      </Panel>

      <Panel title="How each node receives a package">
        {lines.length === 0 ? (
          <p className="text-sm text-muted">No heavy forwarders, indexers or cluster managers recorded.</p>
        ) : (
          <ul className="grid gap-1 text-sm">
            {lines.map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
        )}
        <p className="text-[13px] text-muted">Relay setup for the deployer and deployment servers: Planned (Phase 18).</p>
      </Panel>

      {editing && <NodeDialog key={editing === "new" ? "new" : editing.id} env={env} node={editing === "new" ? null : editing} open onClose={() => setEditing(null)} onSaved={() => void reload()} />}
      <Dialog open={shownDetail != null} onClose={() => setDetail(null)} title={shownDetail ? `Connection test: ${shownDetail.host}` : ""} sheet>
        {shownDetail && <NodeSteps node={shownDetail} envId={env.id} onDone={reload} />}
      </Dialog>
      <Dialog open={discovering} onClose={() => setDiscovering(false)} title={`Re-discover ${env.name}`} description="Code re-reads the topology from a search head. Nodes already here are marked; nothing changes without a tick." sheet>
        {discovering && (
          <DiscoverPanel
            env={env}
            onConfirmed={(added) => {
              setDiscovering(false);
              setSaid(`Added ${added} ${added === 1 ? "node" : "nodes"}.`);
              void reload();
            }}
          />
        )}
      </Dialog>
      <Confirm
        open={removing !== null}
        onClose={() => setRemoving(null)}
        title={`Remove ${removing?.host ?? ""} from ${env.name}?`}
        confirm="Remove node"
        destructive
        onConfirm={async () => {
          await api(`/environments/${env.id}/nodes/${removing!.id}`, { method: "DELETE" });
          await reload();
        }}
      >
        <ConfirmContext />
        <p className="text-sm">Deletes this node and its credentials from {env.name}. The host itself is not touched.</p>
      </Confirm>
    </div>
  );
}

function TestNode({ id, node, onDone }: { id: string; node: EnvNode; onDone: () => Promise<void> }) {
  return (
    <ActionButton size="sm" variant="outline" busyLabel="Testing…" run={async () => (await postJson(`/environments/${id}/nodes/${node.id}/test`, {}), await onDone())}>
      Test {node.host}
    </ActionButton>
  );
}

/** The node's last test, step by step, each with its result and the fix. */
function NodeSteps({ node, envId, onDone }: { node: EnvNode; envId: string; onDone: () => Promise<void> }) {
  const check = node.last_check;
  return (
    <div className="grid gap-3">
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <CheckBadge check={check} /> {node.last_checked_at && when(node.last_checked_at)}
      </p>
      {check ? (
        <ol className="grid gap-2" aria-label="Test steps">
          {check.steps.map((s, i) => (
            <li key={i} className="grid gap-0.5 rounded-md bg-surface-2 p-2 text-sm">
              <span className="flex items-center gap-2 font-medium">
                {s.ok ? <CircleCheck aria-hidden className="h-4 w-4 text-good" /> : <CircleX aria-hidden className="h-4 w-4 text-bad" />}
                {STEP_WORD[s.name] ?? s.name}: {s.ok ? "Passed" : "Failed"}
              </span>
              {s.detail && <span className="break-words text-muted">{s.detail}</span>}
              {!s.ok && s.fix && <span className="break-words">Fix: {s.fix}</span>}
            </li>
          ))}
        </ol>
      ) : (
        <p className="text-sm text-muted">Not tested yet.</p>
      )}
      <TestNode id={envId} node={node} onDone={onDone} />
    </div>
  );
}
