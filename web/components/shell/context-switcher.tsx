"use client";

import { FlaskConical, X } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useId, useState } from "react";

// shortcut: one sandbox environment (`lab`) and no customers until Phase 17 adds them; then this
// becomes customer first, then that customer's environments (information-architecture.md).
export const ENVIRONMENTS = [{ id: "lab", label: "lab", kind: "Sandbox" }] as const;

/** The current context from the URL (`?env=`): a filter for lists, never an action's target. */
export function useEnvironment(): string {
  const env = useSearchParams().get("env");
  return ENVIRONMENTS.some((e) => e.id === env) ? env! : "";
}

export function ContextSwitcher() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const env = useEnvironment();
  const id = useId();
  const [said, setSaid] = useState("");

  function pick(next: string) {
    const q = new URLSearchParams(params.toString());
    if (next) q.set("env", next);
    else q.delete("env");
    const s = q.toString();
    router.replace(`${pathname}${s ? `?${s}` : ""}`, { scroll: false });
    setSaid(next ? `Showing ${next}` : "Showing the whole platform");
  }

  const current = ENVIRONMENTS.find((e) => e.id === env);
  return (
    <div className="flex items-center gap-2">
      <label htmlFor={id} className="text-[13px] text-muted">
        Environment
      </label>
      <select
        id={id}
        value={env}
        onChange={(e) => pick(e.target.value)}
        aria-describedby={`${id}-note`}
        className="h-9 max-w-44 rounded-full border border-line-strong bg-surface-solid px-3 text-sm"
      >
        <option value="">Platform (all)</option>
        {ENVIRONMENTS.map((e) => (
          <option key={e.id} value={e.id}>
            {e.label} ({e.kind})
          </option>
        ))}
      </select>
      <span id={`${id}-note`} className="sr-only">
        Filters lists only. Customers and more environments arrive in Phase 17.
      </span>
      {current && (
        <>
          <span className="hidden items-center gap-1 rounded-full bg-run-bg px-2 py-0.5 text-[13px] text-run sm:inline-flex">
            <FlaskConical aria-hidden className="h-3.5 w-3.5" /> {current.kind}
          </span>
          <button type="button" onClick={() => pick("")} aria-label="Show the whole platform" className="rounded-full p-1.5 text-muted hover:bg-surface-2 hover:text-fg">
            <X aria-hidden className="h-4 w-4" />
          </button>
        </>
      )}
      <span aria-live="polite" className="sr-only">
        {said}
      </span>
    </div>
  );
}
