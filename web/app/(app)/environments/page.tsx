"use client";

import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useId, useState } from "react";

import { AdminOnly, useSession } from "@/components/auth/session";
import { EnvBand, HealthBadge, KindBadge, ModelBadge } from "@/components/environments/badges";
import { SectionHeader } from "@/components/environments/section";
import { useEnvironments } from "@/components/environments/use-environments";
import { useContextHref } from "@/components/shell/nav";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { Label } from "@/components/ui/input";
import { api, type Customer, type Environment, type Health } from "@/lib/api";
import { ATTENTION, customerNames, DELIVERY_WORD, HEALTH, KIND_WORD, MODEL_WORD, servesCustomer } from "@/lib/environments";
import { SANDBOX } from "@/lib/settings-rules";
import { cn } from "@/lib/utils";

const SELECT = "h-9 rounded-md border border-line-strong bg-surface-solid px-2 text-sm";
type Filters = { kind: string; model: string; health: string; delivery: string };
const NONE: Filters = { kind: "", model: "", health: "", delivery: "" };

/** Grouped by customer, shared environments in their own group, sandboxes last; attention first. */
function groups(envs: Environment[], customers: Customer[]): [string, Environment[]][] {
  const by = new Map<string, Environment[]>();
  const key = (e: Environment) => (e.kind === "sandbox" ? "~sandbox" : e.model === "msp_shared" ? "~shared" : (customers.find((c) => c.id === e.customer_id)?.name ?? e.customer_id ?? ""));
  for (const e of envs) by.set(key(e), [...(by.get(key(e)) ?? []), e]);
  const rank = (k: string) => (k === "~sandbox" ? 2 : k === "~shared" ? 1 : 0);
  const name = (k: string) => (k === "~sandbox" ? "Sandboxes" : k === "~shared" ? "Shared (MSSP)" : k);
  return [...by.entries()]
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([k, list]) => [name(k), list.sort((x, y) => ATTENTION[x.health] - ATTENTION[y.health] || x.name.localeCompare(y.name))]);
}

export default function EnvironmentsPage() {
  const { isAdmin } = useSession();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const withContext = useContextHref();
  const { envs, customers, error, reload } = useEnvironments();
  const [filters, setFilters] = useState<Filters>(NONE);
  const id = useId();
  const customer = params.get("customer") ?? "";
  const selected = params.get("env") ?? "";

  function setCustomer(c: string) {
    const q = new URLSearchParams(params.toString());
    if (c) q.set("customer", c);
    else q.delete("customer");
    q.delete("env");
    const s = q.toString();
    router.replace(`${pathname}${s ? `?${s}` : ""}`, { scroll: false });
  }

  const shown = (envs ?? []).filter(
    (e) =>
      (!customer || servesCustomer(e, customer, envs ?? [])) &&
      (!filters.kind || e.kind === filters.kind) &&
      (!filters.model || e.model === filters.model) &&
      (!filters.health || e.health === filters.health) &&
      (!filters.delivery || e.delivery_mode === filters.delivery),
  );
  const filtered = customer !== "" || Object.values(filters).some(Boolean);
  const onlySandbox = envs !== null && !envs.some((e) => e.kind === "production");

  const filter = (name: keyof Filters, label: string, options: [string, string][]) => (
    <div className="grid gap-1">
      <Label htmlFor={`${id}-${name}`} className="text-[13px] text-muted">
        {label}
      </Label>
      <select id={`${id}-${name}`} value={filters[name]} onChange={(e) => setFilters({ ...filters, [name]: e.target.value })} className={SELECT}>
        <option value="">All</option>
        {options.map(([v, w]) => (
          <option key={v} value={v}>
            {w}
          </option>
        ))}
      </select>
    </div>
  );

  return (
    <div className="grid gap-6">
      <SectionHeader
        action={
          <AdminOnly>
            <Button asChild>
              <Link href="/environments/new">Add environment</Link>
            </Button>
          </AdminOnly>
        }
      />
      {error ? (
        <div role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
          <Button className="mt-2" size="sm" variant="outline" onClick={reload}>
            Try again
          </Button>
        </div>
      ) : envs === null ? (
        <p aria-busy="true" className="text-sm text-muted">
          Loading…
        </p>
      ) : (
        <>
          <div role="group" aria-label="Filters" className="glass flex flex-wrap items-end gap-3 p-3">
            <div className="grid gap-1">
              <Label htmlFor={`${id}-customer`} className="text-[13px] text-muted">
                Customer
              </Label>
              <select id={`${id}-customer`} value={customer} onChange={(e) => setCustomer(e.target.value)} className={SELECT}>
                <option value="">All customers</option>
                {customers.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </div>
            {filter("kind", "Kind", Object.entries(KIND_WORD))}
            {filter("model", "Model", Object.entries(MODEL_WORD))}
            {filter("health", "Health", (Object.keys(HEALTH) as Health[]).map((h) => [h, HEALTH[h].word]))}
            {filter("delivery", "Delivery", Object.entries(DELIVERY_WORD))}
            {filtered && (
              <Button variant="ghost" size="sm" onClick={() => (setFilters(NONE), setCustomer(""))}>
                Clear filters
              </Button>
            )}
          </div>
          {onlySandbox && !filtered && (
            <p className="glass p-4 text-sm">
              {isAdmin ? (
                <>
                  No production environment yet. Your sandbox is ready; add the Splunk your add-ons should run on.{" "}
                  <Link href="/environments/new" className="underline underline-offset-2">
                    Add environment
                  </Link>
                </>
              ) : (
                "Only the sandbox is set up."
              )}
            </p>
          )}
          {shown.length === 0 ? (
            <p className="text-sm text-muted">
              No environments match these filters.{" "}
              <button type="button" className="underline underline-offset-2" onClick={() => (setFilters(NONE), setCustomer(""))}>
                Clear filters
              </button>
            </p>
          ) : (
            groups(shown, customers).map(([group, list]) => (
              <section key={group} aria-label={group} className="grid gap-3">
                <h2 className="text-base font-semibold">{group}</h2>
                <ul className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
                  {list.map((e) => (
                    <EnvCard key={e.id} env={e} customers={customers} selected={e.id === selected} href={withContext(`/environments/${e.id}/overview`)} onTested={reload} />
                  ))}
                </ul>
              </section>
            ))
          )}
        </>
      )}
    </div>
  );
}

function EnvCard({ env, customers, selected, href, onTested }: { env: Environment; customers: Customer[]; selected: boolean; href: string; onTested: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | Error>("");
  const who = customerNames(env, customers);
  const more = env.problems.length - 2;

  async function test() {
    setBusy(true);
    setError("");
    try {
      await api(`/environments/${env.id}/test`, { method: "POST" });
      onTested();
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li aria-label={env.name} className={cn("glass grid content-start gap-2 p-4", selected && "ring-2 ring-focus")}>
      <EnvBand kind={env.kind} />
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="font-mono text-base font-semibold break-all">{env.name}</h3>
        <HealthBadge health={env.health} />
      </div>
      {selected && <p className="text-[13px] text-muted">Selected in the context switcher</p>}
      <p className="flex flex-wrap items-center gap-2 text-sm">
        {who && <span>{who}</span>}
        <KindBadge kind={env.kind} />
        <ModelBadge model={env.model} />
      </p>
      <p className="text-sm text-muted">
        Splunk {env.splunk_version ?? "unknown"} · CIM {env.cim_version ?? "unknown"} · {DELIVERY_WORD[env.delivery_mode] ?? env.delivery_mode}
      </p>
      {env.sandbox_id && <p className="text-sm text-muted">Sandbox: {env.sandbox_id}</p>}
      {env.problems.length > 0 && (
        <ul className="grid gap-1" aria-label={`Needs attention: ${env.name}`}>
          {env.problems.slice(0, 2).map((p, i) => (
            <li key={i} className="flex items-start gap-1 text-sm text-warn">
              <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
              <span className="break-words">{p}</span>
            </li>
          ))}
          {more > 0 && (
            <li>
              <Link href={href} className="text-sm underline underline-offset-2">
                +{more} more<span className="sr-only"> for {env.name}</span>
              </Link>
            </li>
          )}
        </ul>
      )}
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      <div className="mt-auto flex flex-wrap items-center justify-end gap-2">
        <Button asChild variant="outline" size="sm">
          <Link href={href}>
            Open<span className="sr-only"> {env.name}</span>
          </Link>
        </Button>
        {env.connected && env.id !== SANDBOX && (
          <AdminOnly>
            <Button size="sm" variant="outline" disabled={busy} onClick={test}>
              {busy ? "Testing…" : "Test connection"}
              <span className="sr-only"> {env.name}</span>
            </Button>
          </AdminOnly>
        )}
      </div>
    </li>
  );
}
