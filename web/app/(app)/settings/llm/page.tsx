"use client";

import { Plus, TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { AdminOnly } from "@/components/auth/session";
import { LlmTest } from "@/components/settings/connection-tests";
import { GroupForm } from "@/components/settings/group-form";
import { AgentsTable, KillSwitch, ProviderDialog, ProvidersTable } from "@/components/settings/llm-registry";
import { SettingsHeader } from "@/components/settings/page-header";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { api, type AgentAssignment, type LlmPreset, type LlmProvider, type LlmUsage } from "@/lib/api";
import { LLM_NEEDS } from "@/lib/settings-rules";

export default function LlmSettings() {
  const [dirty, setDirty] = useState(false);
  const [providers, setProviders] = useState<LlmProvider[] | null>(null);
  const [agents, setAgents] = useState<AgentAssignment[] | null>(null);
  const [presets, setPresets] = useState<LlmPreset[]>([]);
  const [kill, setKill] = useState<boolean | null>(null);
  const [killFailed, setKillFailed] = useState(false);
  const [error, setError] = useState<string | Error>("");
  const [message, setMessage] = useState("");
  const [dialog, setDialog] = useState<{ editing: LlmProvider | null } | null>(null);

  const load = useCallback(() => {
    Promise.all([api<{ providers: LlmProvider[] }>("/llm/providers"), api<{ agents: AgentAssignment[] }>("/llm/agents")]).then(([p, a]) => {
      setProviders(p.providers);
      setAgents(a.agents);
    }, setError);
  }, []);
  useEffect(() => {
    load();
    api<{ presets: LlmPreset[] }>("/llm/presets").then((r) => setPresets(r.presets), setError);
    api<LlmUsage>("/llm/usage").then((u) => setKill(u.kill_switch), () => setKillFailed(true));
  }, [load]);
  const saved = (m: string) => (setMessage(m), load());
  const v1row = providers?.find((p) => p.source === "v1");
  const v1 = Boolean(v1row);

  return (
    <div className="grid gap-6">
      <SettingsHeader title="LLM providers and agents" description="The models agents use: a provider registry, a primary and an optional fallback per agent, and the kill switch.">
        <AdminOnly>
          <Button onClick={() => setDialog({ editing: null })}>
            <Plus aria-hidden className="h-4 w-4" /> Add provider
          </Button>
        </AdminOnly>
      </SettingsHeader>
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      <KillSwitch on={kill} failed={killFailed} onChange={setKill} />
      <p role="status" aria-live="polite" className="text-sm text-good empty:hidden">
        {message}
      </p>

      <section aria-labelledby="providers-title" className="glass overflow-hidden">
        <div className="border-b border-line px-4 py-3">
          <h2 id="providers-title" className="text-base font-semibold">
            Providers
          </h2>
          <p className="text-sm text-muted">Test runs the capability probe; a provider must pass before an agent can use it.</p>
        </div>
        {providers === null ? (
          <p aria-busy="true" className="p-4 text-sm text-muted">
            Loading…
          </p>
        ) : (
          <ProvidersTable providers={providers} onEdit={(p) => setDialog({ editing: p })} onChanged={load} onMessage={setMessage} />
        )}
      </section>

      <section aria-labelledby="agents-title" className="glass overflow-hidden">
        <div className="border-b border-line px-4 py-3">
          <h2 id="agents-title" className="text-base font-semibold">
            Agents
          </h2>
          <p className="text-sm text-muted">Each agent&apos;s primary model and optional fallback. Each row saves on its own.</p>
        </div>
        {agents === null || providers === null ? (
          <p aria-busy="true" className="p-4 text-sm text-muted">
            Loading…
          </p>
        ) : (
          <AgentsTable agents={agents} providers={providers} onSaved={saved} />
        )}
      </section>

      {v1 && (
        <div className="glass grid gap-3 p-4">
          {v1row?.problem && (
            <p className="flex items-start gap-2 rounded-md border border-warn bg-warn-bg p-2 text-sm">
              <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
              <span>
                <span className="font-semibold">Warning:</span> {v1row.problem}
              </span>
            </p>
          )}
          <GroupForm
            group="llm"
            only={["base_url", "model", "api_key"]}
            title="Default provider"
            description="The v1 settings, used while the registry is empty. Test uses the saved settings: one tiny request, at most 15 seconds."
            needsWith={LLM_NEEDS}
            onDirty={setDirty}
            onSaved={load}
          >
            <LlmTest dirty={dirty} />
          </GroupForm>
        </div>
      )}

      <ProviderDialog
        open={dialog !== null}
        editing={dialog?.editing ?? null}
        presets={presets}
        onClose={() => setDialog(null)}
        onDone={(_, m) => {
          setDialog(null);
          saved(m);
        }}
      />
    </div>
  );
}
