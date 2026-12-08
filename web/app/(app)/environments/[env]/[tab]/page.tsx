"use client";

import { useParams } from "next/navigation";

import { CimTab } from "@/components/environments/cim-tab";
import { ClientsTab } from "@/components/environments/clients-tab";
import { ConnectionTab } from "@/components/environments/connection-tab";
import { CredentialsTab } from "@/components/environments/credentials-tab";
import { TABS, useEnv } from "@/components/environments/env-context";
import { DangerTab, DataPolicyTab, DeploymentTab, HistoryTab, OverviewTab, PlannedTab, SandboxTab } from "@/components/environments/tabs";

const BUILT: Record<string, () => React.ReactNode> = {
  overview: OverviewTab,
  connection: ConnectionTab,
  credentials: CredentialsTab,
  clients: ClientsTab,
  deployment: DeploymentTab,
  cim: CimTab,
  sandbox: SandboxTab,
  "data-policy": DataPolicyTab,
  history: HistoryTab,
  "danger-zone": DangerTab,
};

export default function EnvironmentTab() {
  const { tab } = useParams<{ tab: string }>();
  const { env } = useEnv();
  const t = TABS.find((x) => x.id === tab && x.show(env));
  if (!t) return <p className="text-sm text-muted">This environment has no such tab.</p>;
  if (t.planned) return <PlannedTab label={t.label} phase={t.planned} />;
  const Tab = BUILT[t.id]!;
  return <Tab />;
}
