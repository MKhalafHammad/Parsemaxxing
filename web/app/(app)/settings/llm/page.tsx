"use client";

import { useState } from "react";

import { LlmTest } from "@/components/settings/connection-tests";
import { GroupForm } from "@/components/settings/group-form";
import { SettingsHeader } from "@/components/settings/page-header";
import { LLM_NEEDS } from "@/lib/settings-rules";


export default function LlmSettings() {
  const [dirty, setDirty] = useState(false);
  return (
    <div className="grid gap-6">
      <SettingsHeader title="LLM provider" description="The OpenAI-compatible endpoint every agent uses. Providers per agent arrive in Phase 16." />
      <div className="glass p-4">
        <GroupForm group="llm" title="Provider" description="Test uses the saved settings: one tiny request, at most 15 seconds." needsWith={LLM_NEEDS} onDirty={setDirty}>
          <LlmTest dirty={dirty} />
        </GroupForm>
      </div>
    </div>
  );
}
