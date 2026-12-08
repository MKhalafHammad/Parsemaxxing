"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { useContextHref } from "@/components/shell/nav";
import { cn } from "@/lib/utils";

const TABS = [
  { label: "Environments", href: "/environments" },
  { label: "Customers", href: "/environments/customers" },
  { label: "CIM library", href: "/environments/cim-library" },
  { label: "Spec bundles", href: "/environments/spec-bundles" },
];

/** The Environments section title and its tabs (links; a CIM version page keeps CIM library current). */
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
          {TABS.map((t) => {
            const current = pathname === t.href || (t.href !== "/environments" && pathname.startsWith(`${t.href}/`));
            return (
            <li key={t.href}>
              <Link
                href={withContext(t.href)}
                aria-current={current ? "page" : undefined}
                className={cn("-mb-px flex min-h-9 items-center border-b-2 border-transparent px-3 text-sm text-muted hover:text-fg", current && "border-focus font-semibold text-fg")}
              >
                {t.label}
              </Link>
            </li>
            );
          })}
        </ul>
      </nav>
    </div>
  );
}
