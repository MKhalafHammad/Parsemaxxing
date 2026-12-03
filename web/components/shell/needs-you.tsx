"use client";

import { Bell, CircleX, Hand, KeyRound, ListChecks } from "lucide-react";
import Link from "next/link";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

import { Popover } from "@/components/shell/popover";
import { Button } from "@/components/ui/button";
import { api, BACKGROUND, type NeedsYou, type NeedsYouItem } from "@/lib/api";
import { STATUS_TEXT } from "@/lib/status";
import { cn, when } from "@/lib/utils";

const POLL_MS = 30_000;

type Copy = { key: string; title: string; detail: string; href: string; action: string; urgent: boolean; icon: typeof Hand };

/** The words for one item (copy.md); engine strings are only ever rendered as text. */
export function describe(item: NeedsYouItem): Copy {
  const job = item.job ?? "";
  const run = { detail: item.file_name ?? "", href: `/runs/${job}` };
  switch (item.kind) {
    case "profile_review":
      return { key: `p-${job}`, title: `Review the profile of run ${job}`, ...run, action: "Review profile", urgent: false, icon: Hand };
    case "awaiting_approval":
      return { key: `a-${job}`, title: `Approve or reject run ${job}`, ...run, action: "Review and decide", urgent: false, icon: Hand };
    case "run_failed":
      return { key: `f-${job}`, title: `Run ${job}: ${STATUS_TEXT[item.status ?? ""] ?? item.status ?? "Failed"}`, ...run, action: "Open run", urgent: true, icon: CircleX };
    case "token_expiring": {
      const days = item.days_left ?? 0;
      return {
        key: `t-${item.token_id}`,
        title: `API token "${item.name ?? ""}" expires in ${days} ${days === 1 ? "day" : "days"}`,
        detail: "Create a replacement, then revoke this one.",
        href: "/settings/api-tokens",
        action: "Open API tokens",
        urgent: days <= 3,
        icon: KeyRound,
      };
    }
    case "setup_incomplete": {
      const n = item.open?.length ?? 0;
      return { key: "setup", title: `Setup isn't finished: ${n} ${n === 1 ? "step" : "steps"} left`, detail: "Runs need a tested LLM provider and sandbox.", href: "/setup/continue", action: "Continue setup", urgent: false, icon: ListChecks };
    }
    default:
      return { key: `x-${item.kind}-${job}`, title: item.kind, detail: "", href: "/", action: "Open", urgent: false, icon: Hand };
  }
}

type State = { data: NeedsYou | null; error: boolean; reload: () => void; killSwitch: boolean };
const NeedsYouContext = createContext<State>({ data: null, error: false, reload: () => undefined, killSwitch: false });
export const useNeedsYou = () => useContext(NeedsYouContext);

/** Polls GET /needs-you (a background read, paused in a hidden tab) for the bell and Overview. */
export function NeedsYouProvider({ children }: { children: React.ReactNode }) {
  const [data, setData] = useState<NeedsYou | null>(null);
  const [error, setError] = useState(false);
  const [announce, setAnnounce] = useState("");
  const [killSwitch, setKillSwitch] = useState(false);
  const seen = useRef<Set<string> | null>(null);

  const reload = useCallback(() => {
    if (document.hidden) return;
    // The kill switch state for the shell banner, on the same timer (a failed read keeps the last state).
    api<{ kill_switch: boolean }>("/llm/usage", BACKGROUND).then((u) => setKillSwitch(u.kill_switch === true), () => undefined);
    api<NeedsYou>("/needs-you", BACKGROUND).then(
      (d) => {
        const keys = d.items.map((i) => describe(i).key);
        if (seen.current) {
          const fresh = d.items.filter((i) => !seen.current!.has(describe(i).key));
          // Announced once, politely; never moves focus. The first load is not "new".
          if (fresh.length) setAnnounce(`New: ${fresh.map((i) => describe(i).title).join("; ")}`);
        }
        seen.current = new Set(keys);
        setData(d);
        setError(false);
      },
      () => setError(true),
    );
  }, []);

  useEffect(() => {
    reload();
    const t = setInterval(reload, POLL_MS);
    return () => clearInterval(t);
  }, [reload]);

  return (
    <NeedsYouContext.Provider value={{ data, error, reload, killSwitch }}>
      {children}
      <div aria-live="polite" className="sr-only">
        {announce}
      </div>
    </NeedsYouContext.Provider>
  );
}

/** The list (bell panel and Overview). Viewers see the same items with "Open" only. */
export function NeedsYouList({ items, admin, limit }: { items: NeedsYouItem[]; admin: boolean; limit?: number }) {
  const shown = limit ? items.slice(0, limit) : items;
  return (
    <ul className="grid gap-2">
      {shown.map((item) => {
        const c = describe(item);
        const Icon = c.icon;
        const act = admin && item.actionable;
        return (
          <li key={c.key} className={cn("flex flex-wrap items-center gap-3 rounded-lg border-l-4 bg-surface-2 p-3", c.urgent ? "border-l-bad" : "border-l-warn")}>
            <Icon aria-hidden className={cn("h-4 w-4 shrink-0", c.urgent ? "text-bad" : "text-warn")} />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium break-words">
                {c.urgent && <span className="text-bad">Urgent: </span>}
                {c.title}
              </p>
              {(c.detail || item.at) && (
                <p className="text-[13px] break-all text-muted">
                  {c.detail && <span className="font-mono">{c.detail}</span>}
                  {c.detail && item.at ? " · " : ""}
                  {item.at && when(item.at)}
                </p>
              )}
            </div>
            <Button asChild size="sm" variant={act ? "default" : "outline"}>
              <Link href={c.href}>
                {act ? c.action : "Open"}
                <span className="sr-only">: {c.title}</span>
              </Link>
            </Button>
          </li>
        );
      })}
    </ul>
  );
}

export function NeedsYouBell({ admin }: { admin: boolean }) {
  const { data } = useNeedsYou();
  const count = data?.count ?? 0;
  return (
    <Popover
      label={
        <>
          <Bell aria-hidden className="h-4 w-4" />
          <span className="sr-only">Needs you, </span>
          <span className={cn("min-w-5 rounded-full px-1.5 text-[12px] font-semibold tabular-nums", count ? "bg-warn-bg text-warn" : "bg-surface-2 text-muted")}>
            {count}
          </span>
          <span className="sr-only"> {count === 1 ? "item" : "items"}</span>
        </>
      }
      panelClassName="w-96"
    >
      {(
        <div className="grid gap-2 p-1">
          <p className="px-1 text-sm font-semibold">{admin ? "Needs you" : "Waiting on an admin"}</p>
          {data === null ? (
            <p className="px-1 text-sm text-muted">Couldn&apos;t load the list. It will try again shortly.</p>
          ) : count === 0 ? (
            <p className="px-1 text-sm text-muted">{admin ? "Nothing needs you." : "Nothing is waiting on an admin."}</p>
          ) : (
            <NeedsYouList items={data.items} admin={admin} limit={6} />
          )}
          {count > 6 && (
            <Link href="/#needs-you" className="px-1 text-sm underline underline-offset-2">
              Show all {count}
            </Link>
          )}
        </div>
      )}
    </Popover>
  );
}
