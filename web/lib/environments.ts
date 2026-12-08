import type { Customer, Environment, EnvNode, Health, NodeRole } from "@/lib/api";

// Words for environments, nodes and health (docs/ux/copy.md "Environments and nodes"). Display
// only: the engine decides health and every rule; the UI names what it reports.
export const HEALTH: Record<Health, { word: string; tone: "good" | "warn" | "bad" | "neutral" }> = {
  ok: { word: "Healthy", tone: "good" },
  warning: { word: "Warning", tone: "warn" },
  failing: { word: "Failing", tone: "bad" },
  untested: { word: "Not tested", tone: "neutral" },
  offline: { word: "No connection (handoff only)", tone: "neutral" },
};
// Attention first (screens-environments.md "Environments list").
export const ATTENTION: Record<Health, number> = { failing: 0, warning: 1, untested: 2, ok: 3, offline: 4 };

export const ROLE_WORD: Record<NodeRole, string> = {
  standalone: "Standalone",
  search_head: "Search head",
  shc_deployer: "SHC deployer",
  shc_member: "SHC member",
  cluster_manager: "Cluster manager",
  indexer: "Indexer",
  heavy_forwarder: "Heavy forwarder",
  deployment_server: "Deployment server",
};
export const ROLES = Object.keys(ROLE_WORD) as NodeRole[];

/** "HF-DS" and "DS for HFs" are combined labels (screens-environments.md "Connection tab"). */
export function roleLabels(n: Pick<EnvNode, "roles" | "serves">): { label: string; title?: string }[] {
  const hf = n.roles.includes("heavy_forwarder");
  const ds = n.roles.includes("deployment_server");
  const rest = n.roles.filter((r) => !(ds && (r === "deployment_server" || (hf && r === "heavy_forwarder")))).map((r) => ({ label: ROLE_WORD[r] }));
  if (hf && ds) return [{ label: "HF-DS", title: "A heavy forwarder that is also a deployment server" }, ...rest];
  if (ds && n.serves.includes("heavy_forwarders")) return [{ label: "DS for HFs", title: "A deployment server whose clients are heavy forwarders" }, ...rest];
  if (ds) return [{ label: ROLE_WORD.deployment_server }, ...rest];
  return rest;
}

/** How each heavy forwarder will receive a package (design 7.1), or null for nodes that never do. */
export function deliveryLine(n: EnvNode, nodes: EnvNode[]): string | null {
  const name = n.host;
  if (n.receives === "never") return `${name}: Recorded for discovery and read-only checks. Never receives packages.`;
  if (!n.roles.includes("heavy_forwarder")) return null;
  const ds = nodes.find((x) => x.id === n.ds_node_id);
  if (n.receives === "via_ds" && ds) return `${name}: client of ${ds.host} (DS for HFs): through ${ds.host}`;
  if (n.roles.includes("deployment_server")) return `${name}: HF-DS, not a client of a DS for HFs: installed directly`;
  return `${name}: not a client of a DS for HFs: installed directly`;
}

export const KIND_WORD = { production: "Production", sandbox: "Sandbox" } as const;
export const MODEL_WORD = { dedicated: "Dedicated", msp_shared: "Shared (MSSP)" } as const;
export const DELIVERY_WORD = { handoff: "Handoff delivery", managed: "Managed delivery" } as const;

/** "Globex", "Globex, Initech" or "" for a sandbox: names from the customers list. */
export function customerNames(e: Pick<Environment, "customer_id" | "customers">, customers: Customer[]): string {
  const ids = e.customer_id ? [e.customer_id] : e.customers;
  return ids.map((id) => customers.find((c) => c.id === id)?.name ?? id).join(", ");
}

/** Does this environment belong to (or serve) the customer? Sandboxes follow their production environments. */
export function servesCustomer(e: Environment, customer: string, all: Environment[]): boolean {
  if (e.customer_id === customer || e.customers.includes(customer)) return true;
  return e.kind === "sandbox" && all.some((p) => p.sandbox_id === e.id && (p.customer_id === customer || p.customers.includes(customer)));
}

// The environment id is the settings scope name (engine environments.id). `new` and `customers`
// are pages under /environments, so they can't be environment names.
export const ENV_ID = /^[a-z0-9][a-z0-9_-]{0,62}$/;
export const RESERVED = new Set(["new", "customers", "cim-library", "spec-bundles"]);
export const CUSTOMER_ID = /^[a-z0-9][a-z0-9-]{1,31}$/; // engine CustomerId
