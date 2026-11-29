"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { emptyText, resultDetail, resultHref, resultTitle } from "@/components/shell/search";
import { ErrorText } from "@/components/ui/error-text";
import { api, type SearchResults } from "@/lib/api";

export default function SearchPage() {
  const q = (useSearchParams().get("q") ?? "").trim().slice(0, 100);
  // Each answer remembers its query, so a new query shows "Loading…" without clearing state.
  const [answer, setAnswer] = useState<{ q: string; found?: SearchResults; error?: Error } | null>(null);
  useEffect(() => {
    if (q) api<SearchResults>(`/search?q=${encodeURIComponent(q)}`).then((found) => setAnswer({ q, found }), (error: Error) => setAnswer({ q, error }));
  }, [q]);
  const found = answer?.q === q ? (answer.found ?? null) : null;
  const error = answer?.q === q ? (answer.error ?? "") : "";
  const groups = [
    { title: "Runs", items: found?.results.filter((r) => r.kind === "run") ?? [] },
    { title: "Add-ons", items: found?.results.filter((r) => r.kind === "addon") ?? [] },
  ];
  return (
    <div className="grid gap-6">
      <div>
        <h1 className="text-xl font-semibold">Search</h1>
        <p className="text-sm text-muted">{q ? <>Results for &quot;{q}&quot; in runs and add-ons. Log content is never searched.</> : "Type in the search box at the top (Ctrl K)."}</p>
      </div>
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      {q && !found && !error && (
        <p aria-busy="true" className="text-sm text-muted">
          Loading…
        </p>
      )}
      {found && found.results.length === 0 && <p className="text-sm text-muted">{emptyText(q)}</p>}
      {found?.truncated && <p className="text-sm text-warn">Showing the first 50 results. Narrow the search to see the rest.</p>}
      {groups
        .filter((g) => g.items.length)
        .map((g) => (
          <section key={g.title} aria-labelledby={`g-${g.title}`} className="glass grid gap-2 p-4">
            <h2 id={`g-${g.title}`} className="text-base font-semibold">
              {g.title} ({g.items.length})
            </h2>
            <ul className="grid gap-1">
              {g.items.map((r) => (
                <li key={r.kind === "run" ? r.job : r.app}>
                  <Link href={resultHref(r)} className="font-medium break-all underline underline-offset-2">
                    {resultTitle(r)}
                  </Link>
                  <span className="block text-[13px] break-all text-muted">{resultDetail(r)}</span>
                </li>
              ))}
            </ul>
          </section>
        ))}
    </div>
  );
}
