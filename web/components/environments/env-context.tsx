"use client";

import { createContext, useContext } from "react";

import type { Customer, EnvDetail } from "@/lib/api";
import type { EnvCim } from "@/lib/cim";

// The one environment this page shows (GET /environments/{id}); tabs never load another one's values.
// `cim` is GET /environments/{id}/cim (null while loading; an Error when it failed: the tab says so).
export type EnvState = { env: EnvDetail; customers: Customer[]; reload: () => Promise<void>; cim: EnvCim | Error | null; setCim: (c: EnvCim) => void; reloadCim: () => Promise<void> };
export const EnvContext = createContext<EnvState | null>(null);
export function useEnv(): EnvState {
  const s = useContext(EnvContext);
  if (!s) throw new Error("useEnv outside an environment page");
  return s;
}

export type Tab = { id: string; label: string; show: (e: EnvDetail) => boolean; planned?: string };
const prod = (e: EnvDetail) => e.kind === "production";
// Tab order of design 7.13 (screens-environments.md "Environment page").
export const TABS: Tab[] = [
  { id: "overview", label: "Overview", show: () => true },
  { id: "connection", label: "Connection", show: () => true },
  { id: "credentials", label: "Credentials", show: () => true },
  { id: "clients", label: "Clients and indexes", show: (e) => e.model === "msp_shared" },
  { id: "deployment", label: "Deployment", show: prod },
  { id: "cim", label: "CIM and versions", show: () => true },
  { id: "sandbox", label: "Sandbox", show: prod },
  { id: "data-policy", label: "Data policy", show: prod },
  { id: "discovery", label: "Discovery and drift", show: prod, planned: "21 and 22" },
  { id: "history", label: "History", show: () => true },
  { id: "danger-zone", label: "Danger zone", show: () => true },
];
