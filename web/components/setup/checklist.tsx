"use client";

import { Circle, CircleCheck, CircleDashed, CircleHelp, TriangleAlert } from "lucide-react";
import Link from "next/link";

import type { SetupItem } from "@/lib/api";
import { cn, when } from "@/lib/utils";

// The UI's words for each engine checklist item (GET /setup/status); the engine's `reason` is
// shown under them as text.
export const SETUP_COPY: Record<string, { title: string; why: string; href: string; action: string }> = {
  admin_created: { title: "Create the first admin", why: "Someone has to own the platform.", href: "/setup", action: "Open setup" },
  admin_mfa: { title: "Every admin has MFA", why: "Admins can approve and change settings.", href: "/settings/users", action: "Open Users" },
  llm_configured: { title: "Set up the LLM provider", why: "The agents need a model to write add-ons.", href: "/setup/continue?step=llm", action: "Set up provider" },
  llm_tested: { title: "Test the LLM provider", why: "Runs start only with a provider that answered.", href: "/setup/continue?step=llm", action: "Test provider" },
  splunk_configured: { title: "Connect the sandbox Splunk", why: "Every attempt is tested on the sandbox.", href: "/setup/continue?step=sandbox", action: "Connect sandbox" },
  splunk_tested: { title: "Test the sandbox Splunk", why: "Both tokens must reach the sandbox.", href: "/setup/continue?step=sandbox", action: "Test sandbox" },
  kek_backup_acknowledged: { title: "Back up the key encryption key (KEK)", why: "Without it, stored credentials can't be decrypted after a restore.", href: "/setup/continue?step=kek", action: "Back up the KEK" },
  data_policy: { title: "Allow hosted models, or assign on-prem models", why: "Hosted models are off by default until masking lands (Phase 21), and an agent is assigned to a hosted provider.", href: "/settings/data-policies", action: "Open Data policies" },
  production_environment: { title: "Add a production environment (optional)", why: "Where approved add-ons will run.", href: "/setup/continue?step=production", action: "Open" },
};

export function itemState(i: SetupItem): { word: string; tone: string; Icon: typeof Circle } {
  if (i.unknown) return { word: "Couldn't check", tone: "text-warn", Icon: CircleHelp };
  if (i.done) return { word: "Done", tone: "text-good", Icon: CircleCheck };
  if (i.planned) return { word: "Planned (Phase 17)", tone: "text-muted", Icon: CircleDashed };
  if (i.blocked) return { word: "Blocked", tone: "text-warn", Icon: TriangleAlert };
  return { word: i.optional ? "Optional" : "Not done", tone: "text-muted", Icon: Circle };
}

/** The checklist: each item with its state as icon plus word, why it matters and its next action. */
export function SetupChecklist({ items, actions = true, onRetry }: { items: SetupItem[]; actions?: boolean; onRetry?: () => void }) {
  return (
    <ol className="grid gap-2" aria-label="Setup checklist">
      {items.map((i) => {
        const c = SETUP_COPY[i.id] ?? { title: i.id, why: "", href: "/setup/continue", action: "Open" };
        const s = itemState(i);
        return (
          <li key={i.id} className="flex flex-wrap items-start gap-3 rounded-lg bg-surface-2 p-3">
            <s.Icon aria-hidden className={cn("mt-0.5 h-4 w-4 shrink-0", s.tone)} />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium">
                {c.title} <span className={cn("text-[13px] font-normal", s.tone)}>· {s.word}</span>
              </p>
              <p className="text-[13px] text-muted">
                {c.why}
                {i.reason && !i.planned ? ` ${i.reason}` : ""}
                {typeof i.last_test_at === "string" && <> Last test {when(i.last_test_at)}.</>}
              </p>
            </div>
            {i.unknown && onRetry ? (
              <button type="button" onClick={onRetry} className="text-sm underline underline-offset-2">
                Check again<span className="sr-only">: {c.title}</span>
              </button>
            ) : actions && !i.done && !i.planned && (
              <Link href={c.href} className="text-sm underline underline-offset-2">
                {c.action}
                <span className="sr-only">: {c.title}</span>
              </Link>
            )}
          </li>
        );
      })}
    </ol>
  );
}
