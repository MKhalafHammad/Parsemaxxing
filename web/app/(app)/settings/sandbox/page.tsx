"use client";

import { useState } from "react";

import { SplunkTestPanel } from "@/components/settings/connection-tests";
import { GroupForm } from "@/components/settings/group-form";
import { SettingsHeader } from "@/components/settings/page-header";
import { SANDBOX, SPLUNK_NEEDS } from "@/lib/settings-rules";


export default function SandboxSettings() {
  const [dirty, setDirty] = useState(false);
  return (
    <div className="grid gap-6">
      <SettingsHeader
        title="Sandbox Splunk"
        description="The standalone Splunk Enterprise where every attempt is tested. It is the environment lab on Environments; its connection is edited here."
        scope="Environment setting: lab (sandbox). Values set here apply only to lab."
      />
      <div className="glass p-4">
        <GroupForm group="splunk" environment={SANDBOX} title="Connection" description="Test checks both tokens, the Splunk version and the CIM add-on." needsWith={SPLUNK_NEEDS} onDirty={setDirty}>
          <SplunkTestPanel dirty={dirty} />
        </GroupForm>
      </div>
    </div>
  );
}
