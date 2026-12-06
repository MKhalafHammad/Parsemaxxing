"use client";

import { useEffect, useState } from "react";

import { settingsGroups, GroupForm } from "@/components/settings/group-form";
import { ImportExport } from "@/components/settings/import-export";
import { SettingsHeader } from "@/components/settings/page-header";
import { ErrorText } from "@/components/ui/error-text";
import type { SettingsGroupSchema } from "@/lib/api";

// Groups with their own page (LLM providers, Sandbox Splunk, Data policies) or their own route
// (LDAP) are not repeated here; every other group is rendered from its schema, so a new group shows up.
const ELSEWHERE = new Set(["llm", "splunk", "data_policy"]);
// The run group's caps live on Budgets; General keeps the rest of it.
const BUDGET_FIELDS = new Set(["daily_token_budget", "llm_slots", "run_cost_cap_usd", "daily_cost_cap_usd"]);
const ORDER = ["ui", "auth", "run", "ingest", "backup"];
const TITLES: Record<string, [string, string]> = {
  ui: ["Appearance", "The theme people see until they pick their own."],
  auth: ["Sign-in and sessions", "Timeouts, lockout and MFA for local accounts. Saving asks for your password."],
  run: ["Runs", "Attempts for every run. Token and cost caps are on Budgets."],
  ingest: ["Ingest limits", "How much sample data a run and a day may send to the sandbox."],
  backup: ["Backups", "Where encrypted backups are addressed."],
};

export default function GeneralSettings() {
  const [groups, setGroups] = useState<SettingsGroupSchema[] | null>(null);
  const [error, setError] = useState<string | Error>("");
  useEffect(() => {
    settingsGroups().then(setGroups, setError);
  }, []);
  const list = (groups ?? [])
    .filter((g) => !g.route && !ELSEWHERE.has(g.group))
    .sort((a, b) => (ORDER.indexOf(a.group) + 1 || 99) - (ORDER.indexOf(b.group) + 1 || 99));
  return (
    <div className="grid gap-6">
      <SettingsHeader title="General" description="Appearance, sessions, runs and limits. Each section saves on its own." />
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      {groups === null && !error && (
        <p aria-busy="true" className="text-sm text-muted">
          Loading…
        </p>
      )}
      {list.map((g) => {
        const [title, description] = TITLES[g.group] ?? [g.group.charAt(0).toUpperCase() + g.group.slice(1), ""];
        return (
          <div key={g.group} className="glass p-4">
            <GroupForm
              group={g.group}
              only={g.group === "run" ? g.fields.map((f) => f.name).filter((n) => !BUDGET_FIELDS.has(n)) : undefined}
              title={title}
              description={description}
              askPassword={g.group === "auth"}
            />
          </div>
        );
      })}
      {groups && <ImportExport />}
    </div>
  );
}
