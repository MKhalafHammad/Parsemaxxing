"use client";

import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { usePathname, useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { EnvBand, HealthBadge, KindBadge, ModelBadge } from "@/components/environments/badges";
import { EnvContext, TABS, type EnvState } from "@/components/environments/env-context";
import { useContextHref } from "@/components/shell/nav";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { api, ApiError, type Customer, type EnvDetail } from "@/lib/api";
import { cimProblems, type EnvCim } from "@/lib/cim";
import { customerNames, ENV_ID } from "@/lib/environments";
import { cn } from "@/lib/utils";

/** One environment per page: the sticky identity header and the tabs, each tab its own URL. */
export default function EnvironmentLayout({ children }: { children: React.ReactNode }) {
  const { env: id, tab } = useParams<{ env: string; tab?: string }>();
  const withContext = useContextHref();
  const [state, setState] = useState<Omit<EnvState, "cim" | "setCim" | "reloadCim"> | null>(null);
  const [cim, setCim] = useState<EnvCim | Error | null>(null);
  const [error, setError] = useState<string | Error>("");
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const header = useRef<HTMLDivElement>(null);

  const reload = useCallback(async () => {
    try {
      const [env, c] = await Promise.all([api<EnvDetail>(`/environments/${id}`), api<{ customers: Customer[] }>("/customers")]);
      setState({ env, customers: c.customers, reload });
      setError("");
    } catch (e) {
      setError(e as Error);
    }
  }, [id]);
  // The environment's CIM state: the CIM and versions tab, its problem mark, Overview and Sandbox.
  const reloadCim = useCallback(async () => {
    await api<EnvCim>(`/environments/${id}/cim`).then(setCim, (e: Error) => setCim(e));
  }, [id]);
  useEffect(() => {
    if (!ENV_ID.test(id)) return;
    void reload();
    void reloadCim();
  }, [id, reload, reloadCim]);

  // The switcher names this page's environment (and its customer), never another one.
  const loaded = state?.env;
  useEffect(() => {
    if (!loaded) return;
    const q = new URLSearchParams(params.toString());
    const cur = q.get("customer") ?? "";
    const customer = loaded.customer_id ?? (loaded.customers.includes(cur) ? cur : "");
    if (q.get("env") === loaded.id && cur === customer) return;
    q.set("env", loaded.id);
    if (customer) q.set("customer", customer);
    else q.delete("customer");
    router.replace(`${pathname}?${q}`, { scroll: false });
  }, [loaded, params, pathname, router]);

  // WCAG 2.4.11: a focused control never hides under the top bar plus this sticky header.
  useEffect(() => {
    const el = header.current;
    if (!el) return;
    const root = document.documentElement;
    const set = () => {
      const top = document.querySelector("header")?.getBoundingClientRect().height ?? 0;
      root.style.scrollPaddingTop = getComputedStyle(el).position === "sticky" ? `${Math.ceil(top + el.offsetHeight + 8)}px` : "";
    };
    const ro = new ResizeObserver(set);
    ro.observe(el);
    window.addEventListener("resize", set);
    set();
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", set);
      root.style.scrollPaddingTop = "";
    };
  }, [loaded]);

  if (!ENV_ID.test(id) || (error instanceof ApiError && error.status === 404)) {
    return (
      <div className="grid gap-2">
        <h1 className="text-xl font-semibold">Environment not found</h1>
        <p className="text-sm text-muted">
          There is no environment with this name.{" "}
          <Link href="/environments" className="underline underline-offset-2">
            Open Environments
          </Link>
        </p>
      </div>
    );
  }
  if (error)
    return (
      <div role="alert" className="text-sm text-bad">
        <ErrorText error={error} />
        <Button className="mt-2" size="sm" variant="outline" onClick={() => void reload()}>
          Try again
        </Button>
      </div>
    );
  if (!state)
    return (
      <p aria-busy="true" className="text-sm text-muted">
        Loading…
      </p>
    );

  const { env } = state;
  const who = customerNames(env, state.customers);
  const failing = env.nodes.filter((n) => n.last_check && !n.last_check.ok).length;
  const note: Record<string, string> = {
    overview: env.problems.length ? `${env.problems.length} ${env.problems.length === 1 ? "problem" : "problems"}` : "",
    connection: failing ? `${failing} failing` : "",
    cim: cim && !(cim instanceof Error) && cimProblems(cim) ? `${cimProblems(cim)} ${cimProblems(cim) === 1 ? "problem" : "problems"}` : "",
  };
  const tabs = TABS.filter((t) => t.show(env));

  return (
    <EnvContext.Provider value={{ ...state, cim, setCim, reloadCim }}>
      <div className="grid gap-4">
        <div ref={header} className="z-20 grid gap-2 rounded-2xl border border-line bg-surface-solid p-3 lg:sticky lg:top-14">
          <EnvBand kind={env.kind} />
          <nav aria-label="Breadcrumb" className="text-[13px] text-muted">
            <Link href={withContext("/environments")} className="underline underline-offset-2">
              Environments
            </Link>{" "}
            / <span className="font-mono">{env.name}</span>
          </nav>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h1 className="font-mono text-xl font-semibold break-all">{env.name}</h1>
            <KindBadge kind={env.kind} />
            <ModelBadge model={env.model} />
            {who && <span className="text-sm">Customer: {who}</span>}
            <HealthBadge health={env.health} />
            <span className="text-sm text-muted">
              Splunk {env.splunk_version ?? "unknown"} · CIM {env.cim_version ?? "unknown"}
            </span>
          </div>
          <div role="tablist" aria-label={`${env.name} tabs`} className="-mb-3 flex flex-wrap gap-x-1">
            {tabs.map((t) => {
              const current = t.id === tab;
              return (
                <Link
                  key={t.id}
                  id={`tab-${t.id}`}
                  role="tab"
                  aria-selected={current}
                  aria-controls={current ? "env-tabpanel" : undefined}
                  href={withContext(`/environments/${env.id}/${t.id}`)}
                  className={cn("flex min-h-9 shrink-0 items-center gap-1 border-b-2 border-transparent px-2 text-sm whitespace-nowrap text-muted hover:text-fg", current && "border-focus font-semibold text-fg")}
                >
                  {t.label}
                  {note[t.id] && (
                    <>
                      <TriangleAlert aria-hidden className="h-3.5 w-3.5 text-warn" />
                      <span className="sr-only">, {note[t.id]}</span>
                    </>
                  )}
                </Link>
              );
            })}
          </div>
        </div>
        <div id="env-tabpanel" role="tabpanel" aria-labelledby={tab ? `tab-${tab}` : undefined} className="min-w-0">
          {children}
        </div>
      </div>
    </EnvContext.Provider>
  );
}
