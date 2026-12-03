"use client";

import {
  Activity,
  BookOpen,
  ChartColumn,
  ChevronsLeft,
  ChevronsRight,
  LayoutDashboard,
  Package,
  Radar,
  Rocket,
  Server,
  Settings,
  Workflow,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { useShellContext } from "@/components/shell/context-switcher";
import { cn } from "@/lib/utils";

type Section = { label: string; icon: LucideIcon; href?: string; match?: RegExp; planned?: number };

// The ten sections of docs/ux/information-architecture.md, in order. A section a later phase
// builds is listed (so the map of the product is visible) but is not a link.
export const SECTIONS: Section[] = [
  { label: "Overview", icon: LayoutDashboard, href: "/", match: /^\/(setup\/continue)?$/ },
  { label: "Runs", icon: Workflow, href: "/runs", match: /^\/runs(\/|$)/ },
  { label: "Discovery", icon: Radar, planned: 21 },
  // The v1 registry, until Add-ons replaces it (Phase 17b).
  { label: "Add-ons", icon: Package, href: "/tas", match: /^\/tas(\/|$)/ },
  { label: "Deployments", icon: Rocket, planned: 18 },
  { label: "Drift", icon: Activity, planned: 22 },
  { label: "Environments", icon: Server, href: "/environments", match: /^\/environments(\/|$)/ },
  { label: "Knowledge", icon: BookOpen, planned: 20 },
  { label: "Analytics", icon: ChartColumn, planned: 19 },
];
const SETTINGS: Section = { label: "Settings", icon: Settings, href: "/settings/general", match: /^\/settings(\/|$)/ };

/** A link that keeps the context switcher's choice (`?customer=&env=`) across sections. */
export function useContextHref() {
  const { customer, env } = useShellContext();
  const q = new URLSearchParams();
  if (customer) q.set("customer", customer);
  if (env) q.set("env", env);
  const s = q.toString();
  return (href: string) => (s ? `${href}${href.includes("?") ? "&" : "?"}${s}` : href);
}

function Item({ s, collapsed, onNavigate }: { s: Section; collapsed: boolean; onNavigate?: () => void }) {
  const pathname = usePathname();
  const withContext = useContextHref();
  const Icon = s.icon;
  const current = s.match?.test(pathname) ?? false;
  const base = "flex min-h-10 items-center gap-3 rounded-lg px-3 text-sm";
  if (!s.href) {
    return (
      <li>
        <span aria-disabled="true" title={collapsed ? `${s.label}: planned (Phase ${s.planned})` : undefined} className={cn(base, "cursor-not-allowed text-subtle")}>
          <Icon aria-hidden className="h-4 w-4 shrink-0" />
          <span className={cn(collapsed && "sr-only")}>
            {s.label} <span className="text-[12px]">Planned (Phase {s.planned})</span>
          </span>
        </span>
      </li>
    );
  }
  return (
    <li>
      <Link
        href={withContext(s.href)}
        onClick={onNavigate}
        aria-current={current ? "page" : undefined}
        title={collapsed ? s.label : undefined}
        className={cn(
          base,
          "border-l-4 border-transparent text-muted hover:bg-surface-2 hover:text-fg",
          current && "border-l-focus bg-surface-2 font-semibold text-fg",
        )}
      >
        <Icon aria-hidden className="h-4 w-4 shrink-0" />
        <span className={cn(collapsed && "sr-only")}>{s.label}</span>
      </Link>
    </li>
  );
}

/** The main navigation: the sections, then Settings apart at the bottom. */
export function MainNav({ collapsed = false, onToggle, onNavigate }: { collapsed?: boolean; onToggle?: () => void; onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className="flex h-full flex-col gap-2 p-2">
      <ul className="grid gap-1">
        {SECTIONS.map((s) => (
          <Item key={s.label} s={s} collapsed={collapsed} onNavigate={onNavigate} />
        ))}
      </ul>
      <ul className="mt-2 grid gap-1 border-t border-line pt-2">
        <Item s={SETTINGS} collapsed={collapsed} onNavigate={onNavigate} />
      </ul>
      {onToggle && (
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={!collapsed}
          aria-label={collapsed ? "Expand the sidebar" : "Collapse the sidebar"}
          title={collapsed ? "Expand the sidebar" : "Collapse the sidebar"}
          className="mt-auto inline-flex min-h-10 items-center gap-3 rounded-lg px-3 text-sm text-muted hover:bg-surface-2 hover:text-fg"
        >
          {collapsed ? <ChevronsRight aria-hidden className="h-4 w-4" /> : <ChevronsLeft aria-hidden className="h-4 w-4" />}
          <span className={cn(collapsed && "sr-only")}>Collapse</span>
        </button>
      )}
    </nav>
  );
}

type SettingsLink = { label: string; href?: string; planned?: number };
// docs/ux/screens-settings.md order, plus the v1 sandbox page that Environments takes over in
// Phase 17 and Settings history.
export const SETTINGS_PAGES: SettingsLink[] = [
  { label: "General", href: "/settings/general" },
  { label: "LLM providers and agents", href: "/settings/llm" },
  { label: "Budgets", href: "/settings/budgets" },
  { label: "Sandbox Splunk", href: "/settings/sandbox" },
  { label: "Authentication and LDAP", href: "/settings/authentication" },
  { label: "Users", href: "/settings/users" },
  { label: "API tokens", href: "/settings/api-tokens" },
  { label: "Data policies", href: "/settings/data-policies" },
  { label: "Security health", href: "/settings/security-health" },
  { label: "Audit log", href: "/settings/audit-log" },
  { label: "Settings history", href: "/settings/history" },
  { label: "About", href: "/settings/about" },
];

export function SettingsNav() {
  const pathname = usePathname();
  const withContext = useContextHref();
  return (
    <nav aria-label="Settings" className="glass p-2 lg:sticky lg:top-24">
      <ul className="flex flex-wrap gap-1 lg:grid">
        {SETTINGS_PAGES.map((p) => (
          <li key={p.label}>
            {p.href ? (
              <Link
                href={withContext(p.href)}
                aria-current={pathname === p.href ? "page" : undefined}
                className="flex min-h-8 items-center rounded-md border-l-4 border-transparent px-3 text-sm text-muted hover:bg-surface-2 hover:text-fg aria-[current=page]:border-l-focus aria-[current=page]:bg-surface-2 aria-[current=page]:font-semibold aria-[current=page]:text-fg"
              >
                {p.label}
              </Link>
            ) : (
              <span aria-disabled="true" className="flex min-h-8 cursor-not-allowed items-center gap-1 px-3 text-sm text-subtle">
                {p.label} <span className="text-[12px]">Planned (Phase {p.planned})</span>
              </span>
            )}
          </li>
        ))}
      </ul>
    </nav>
  );
}
