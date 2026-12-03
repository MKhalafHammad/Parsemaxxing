"use client";

import { GroupForm } from "@/components/settings/group-form";
import { SettingsHeader } from "@/components/settings/page-header";

export default function DataPoliciesPage() {
  return (
    <div className="grid gap-6">
      <SettingsHeader title="Data policies" description="Where samples may go and how long real data is kept. Platform defaults; each production environment overrides them on its Data policy tab." />
      <div className="glass p-4">
        <GroupForm
          group="data_policy"
          title="Model egress"
          description="Whether hosted providers may receive samples. Masking is planned (Phase 21): until then, a hosted provider receives samples exactly as uploaded. Agents assigned to a hosted provider show a warning on LLM providers and agents while this is off."
          confirmSave={(v) =>
            v.hosted_models_allowed === true
              ? { title: "Allow hosted models?", body: "Samples from every customer without its own policy can be sent to hosted providers, unmasked until masking lands (Phase 21).", confirm: "Allow hosted models" }
              : null
          }
        />
      </div>
      <section aria-labelledby="planned-title" className="glass grid gap-2 p-4">
        <h2 id="planned-title" className="text-base font-semibold">
          Coming later
        </h2>
        <ul className="grid gap-1 text-sm text-muted">
          <li>Policies per customer on a shared environment: Planned.</li>
          <li>Real-data retention per customer (0 to 30 days, default 30) is set on Environments, Customers; deletion is enforced from Phase 21.</li>
        </ul>
      </section>
    </div>
  );
}
