"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { useContextHref } from "@/components/shell/nav";
import { cn } from "@/lib/utils";

const TABS = [
  { label: "Environments", href: "/environments" },
  { label: "Customers", href: "/environments/customers" },
];

/** The Environments section title and its tabs (links; CIM library is Phase 17c). */
export function SectionHeader({ action }: { action?: React.ReactNode }) {
  const pathname = usePathname();
  const withContext = useContextHref();
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Environments</h1>
          <p className="text-sm text-muted">Every Splunk Parsemaxxing knows, the customers they serve, and which needs attention.</p>
        </div>
        {action}
      </div>
      <nav aria-label="Environments section">
        <ul className="flex flex-wrap gap-1 border-b border-line">
          {TABS.map((t) => (
            <li key={t.href}>
              <Link
                href={withContext(t.href)}
                aria-current={pathname === t.href ? "page" : undefined}
                className={cn("-mb-px flex min-h-9 items-center border-b-2 border-transparent px-3 text-sm text-muted hover:text-fg", pathname === t.href && "border-focus font-semibold text-fg")}
              >
                {t.label}
              </Link>
            </li>
          ))}
          <li>
            <span aria-disabled="true" className="flex min-h-9 cursor-not-allowed items-center gap-1 px-3 text-sm text-subtle">
              CIM library <span className="text-[12px]">Planned (Phase 17c)</span>
            </span>
          </li>
        </ul>
      </nav>
    </div>
  );
}
