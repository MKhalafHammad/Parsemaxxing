"use client";

import { FlaskConical, Server, X } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useId, useState } from "react";

import { useEnvironments } from "@/components/environments/use-environments";
import { BACKGROUND, type Customer, type Environment } from "@/lib/api";
import { CUSTOMER_ID, ENV_ID, HEALTH, KIND_WORD, servesCustomer } from "@/lib/environments";

/** The current context from the URL (`?customer=&env=`): a filter for lists, never an action's target. */
export function useShellContext(): { customer: string; env: string } {
  const p = useSearchParams();
  const valid = (v: string | null, re: RegExp) => (v && re.test(v) ? v : "");
  return { customer: valid(p.get("customer"), CUSTOMER_ID), env: valid(p.get("env"), ENV_ID) };
}
export const useEnvironment = () => useShellContext().env;

/** Customer's dedicated environments, then shared ones, then sandboxes; with no customer, by customer. */
function grouped(envs: Environment[], customers: Customer[], customer: string): [string, Environment[]][] {
  const out = new Map<string, Environment[]>();
  const add = (k: string, e: Environment) => out.set(k, [...(out.get(k) ?? []), e]);
  for (const e of envs) {
    if (e.kind === "sandbox") continue;
    if (e.model === "msp_shared") continue;
    add(customer ? "Dedicated" : (customers.find((c) => c.id === e.customer_id)?.name ?? e.customer_id ?? "Dedicated"), e);
  }
  for (const e of envs) if (e.kind === "production" && e.model === "msp_shared") add("Shared (MSSP)", e);
  for (const e of envs) if (e.kind === "sandbox") add("Sandboxes", e);
  return [...out.entries()];
}

export function ContextSwitcher() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const { customer, env } = useShellContext();
  const { envs, customers } = useEnvironments(BACKGROUND);
  const id = useId();
  const [said, setSaid] = useState("");

  function pick(nextCustomer: string, nextEnv: string) {
    const q = new URLSearchParams(params.toString());
    for (const [k, v] of [["customer", nextCustomer], ["env", nextEnv]] as const) {
      if (v) q.set(k, v);
      else q.delete(k);
    }
    const s = q.toString();
    router.replace(`${pathname}${s ? `?${s}` : ""}`, { scroll: false });
    const who = customers.find((c) => c.id === nextCustomer)?.name;
    setSaid(nextEnv ? `Showing ${nextEnv}` : who ? `Showing ${who}` : "Showing all customers");
  }

  const all = envs ?? [];
  const listed = customer ? all.filter((e) => servesCustomer(e, customer, all)) : all;
  const current = all.find((e) => e.id === env);
  const select = "h-9 max-w-40 rounded-full border border-line-strong bg-surface-solid px-3 text-sm";
  return (
    <div className="flex flex-wrap items-center gap-2">
      <label htmlFor={`${id}-customer`} className="sr-only">
        Customer
      </label>
      <select id={`${id}-customer`} value={customer} onChange={(e) => pick(e.target.value, "")} aria-describedby={`${id}-note`} className={select}>
        <option value="">All customers</option>
        {customers.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </select>
      <label htmlFor={id} className="text-[13px] text-muted">
        Environment
      </label>
      <select id={id} value={env} onChange={(e) => pick(customer, e.target.value)} aria-describedby={`${id}-note`} className={select}>
        <option value="">{customer ? `All ${customers.find((c) => c.id === customer)?.name ?? customer} environments` : "All environments"}</option>
        {/* A context from a link stays selectable while the list loads or if it is not listed. */}
        {env && !listed.some((e) => e.id === env) && <option value={env}>{env}</option>}
        {grouped(listed, customers, customer).map(([group, list]) => (
          <optgroup key={group} label={group}>
            {list.map((e) => (
              <option key={e.id} value={e.id}>
                {e.name} ({KIND_WORD[e.kind]}, {HEALTH[e.health]?.word ?? e.health})
              </option>
            ))}
          </optgroup>
        ))}
      </select>
      <span id={`${id}-note`} className="sr-only">
        Filters lists only; actions always name their own target.
      </span>
      {current && (
        <span className="hidden items-center gap-1 rounded-full bg-run-bg px-2 py-0.5 text-[13px] text-run sm:inline-flex">
          {current.kind === "sandbox" ? <FlaskConical aria-hidden className="h-3.5 w-3.5" /> : <Server aria-hidden className="h-3.5 w-3.5" />} {KIND_WORD[current.kind]}
        </span>
      )}
      {(customer || env) && (
        <button type="button" onClick={() => pick("", "")} aria-label="Show the whole platform" className="rounded-full p-1.5 text-muted hover:bg-surface-2 hover:text-fg">
          <X aria-hidden className="h-4 w-4" />
        </button>
      )}
      <span aria-live="polite" className="sr-only">
        {said}
      </span>
    </div>
  );
}
