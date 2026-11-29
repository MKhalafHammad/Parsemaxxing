"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { GroupForm } from "@/components/settings/group-form";
import { SettingsHeader } from "@/components/settings/page-header";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { ErrorText } from "@/components/ui/error-text";
import { Meter } from "@/components/ui/status";
import { api, type LlmProvider, type LlmUsage } from "@/lib/api";

const usd = (n: number) => `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
const tone = (used: number, cap: number) => (cap > 0 && used >= cap ? "bad" : cap > 0 && used >= 0.8 * cap ? "warn" : "run");
// The state in words too (never colour alone); it is the meter's aria-valuetext as well.
const pct = (used: number, cap: number) =>
  cap > 0 ? ` (${Math.round((used / cap) * 100)}%)${used >= cap ? " · Cap reached: runs wait until 00:00 UTC" : used >= 0.8 * cap ? " · Near the cap" : ""}` : "";

export default function BudgetsPage() {
  const [usage, setUsage] = useState<LlmUsage | null>(null);
  const [providers, setProviders] = useState<LlmProvider[] | null>(null);
  const [error, setError] = useState<string | Error>("");
  const loadUsage = useCallback(() => {
    api<LlmUsage>("/llm/usage").then(setUsage, setError);
  }, []);
  useEffect(() => {
    loadUsage();
    api<{ providers: LlmProvider[] }>("/llm/providers").then((r) => setProviders(r.providers), setError);
  }, [loadUsage]);

  return (
    <div className="grid gap-6">
      <SettingsHeader title="Budgets" description="Token and cost caps for one run and for one day, across every provider." />
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}

      <section aria-labelledby="today-title" className="glass grid gap-4 p-4">
        <h2 id="today-title" className="text-base font-semibold">
          Use today
        </h2>
        {!usage ? (
          <p aria-busy="true" className="text-sm text-muted">
            Loading…
          </p>
        ) : (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <Meter
                icon
                label="Tokens today"
                value={usage.tokens_today}
                max={usage.daily_token_budget}
                tone={tone(usage.tokens_today, usage.daily_token_budget)}
                text={`${usage.tokens_today.toLocaleString()} of ${usage.daily_token_budget.toLocaleString()} tokens${pct(usage.tokens_today, usage.daily_token_budget)}`}
              />
              <Meter
                icon
                label="Cost today"
                value={usage.cost_today_usd}
                max={usage.daily_cost_cap_usd}
                tone={tone(usage.cost_today_usd, usage.daily_cost_cap_usd)}
                text={`${usd(usage.cost_today_usd)} of ${usd(usage.daily_cost_cap_usd)}${pct(usage.cost_today_usd, usage.daily_cost_cap_usd)}`}
              />
            </div>
            <p className="text-sm">
              {usage.budget_hits_7d === 0 ? "No run hit a budget in the last 7 days." : `${usage.budget_hits_7d} ${usage.budget_hits_7d === 1 ? "budget hit" : "budget hits"} in the last 7 days.`}{" "}
              <span className="text-muted">Budget hits per run: Planned (Phase 19).</span>
            </p>
          </>
        )}
      </section>

      <div className="glass grid gap-6 p-4">
        <GroupForm group="llm" only={["run_token_ceiling"]} title="Per-run token cap" description="Counted across every agent and provider in one run." onSaved={loadUsage} />
      </div>
      <div className="glass grid gap-6 p-4">
        <GroupForm
          group="run"
          only={["run_cost_cap_usd", "daily_token_budget", "daily_cost_cap_usd", "llm_slots"]}
          title="Cost and daily caps"
          description="The per-run cost cap, the daily caps across every provider, and model calls at once."
          onSaved={loadUsage}
        />
      </div>

      <section aria-labelledby="concurrency-title" className="glass overflow-hidden">
        <div className="border-b border-line px-4 py-3">
          <h2 id="concurrency-title" className="text-base font-semibold">
            Calls at once per provider
          </h2>
          <p className="text-sm text-muted">
            Set on each provider.{" "}
            <Link className="underline underline-offset-2" href="/settings/llm">
              Change on LLM providers and agents
            </Link>
          </p>
        </div>
        {providers === null ? (
          <p aria-busy="true" className="p-4 text-sm text-muted">
            Loading…
          </p>
        ) : providers.length === 0 ? (
          <p className="p-4 text-sm text-muted">No providers yet.</p>
        ) : (
          <Table aria-label="Calls at once per provider">
            <THead>
              <Tr>
                <Th scope="col" className="pl-4">Provider</Th>
                <Th scope="col">Calls at once</Th>
                <Th scope="col" className="pr-4">Price per million tokens</Th>
              </Tr>
            </THead>
            <TBody>
              {providers.map((p) => (
                <Tr key={p.id}>
                  <Td className="pl-4">{p.name}</Td>
                  <Td className="tabular-nums">{p.concurrency}</Td>
                  <Td className="pr-4 tabular-nums">
                    {usd(p.price_in_per_mtok)} in · {usd(p.price_out_per_mtok)} out
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        )}
      </section>
    </div>
  );
}
