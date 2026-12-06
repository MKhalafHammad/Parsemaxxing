"use client";

import { Search as SearchIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { forwardRef, useEffect, useId, useRef, useState } from "react";

import { api, ApiError, type SearchResult, type SearchResults } from "@/lib/api";
import { STATUS_TEXT } from "@/lib/status";
import { cn } from "@/lib/utils";

const PER_GROUP = 5;

export const resultHref = (r: SearchResult) => (r.kind === "run" ? `/runs/${r.job}` : `/addons/${encodeURIComponent(r.app)}`);
export const resultTitle = (r: SearchResult) => (r.kind === "run" ? `Run ${r.job}` : r.app);
export const resultDetail = (r: SearchResult) =>
  r.kind === "run"
    ? [STATUS_TEXT[r.status] ?? r.status, r.file_name, r.sourcetype].filter(Boolean).join(" · ")
    : [r.version && `Version ${r.version}`, r.sourcetype].filter(Boolean).join(" · ");
export const emptyText = (q: string) => `No runs or add-ons match "${q}". Try a run ID, a file name, an add-on name or a sourcetype.`;

/** The top bar search: an ARIA combobox over GET /search (runs and add-ons, 5 per group). */
export const GlobalSearch = forwardRef<HTMLInputElement>(function GlobalSearch(_, ref) {
  const router = useRouter();
  const id = useId();
  const [q, setQ] = useState("");
  const [found, setFound] = useState<SearchResults | null>(null);
  const [failed, setFailed] = useState<string>("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const seq = useRef(0);

  useEffect(() => {
    const term = q.trim();
    if (!term) {
      setFound(null);
      return;
    }
    const n = ++seq.current;
    const t = setTimeout(() => {
      api<SearchResults>(`/search?q=${encodeURIComponent(term.slice(0, 100))}`).then(
        (r) => n === seq.current && (setFound(r), setFailed(""), setActive(-1)),
        (e) => n === seq.current && (setFound(null), setFailed(e instanceof ApiError && e.retryAfter !== null ? `Too many searches. Try again in ${e.retryAfter} s.` : "Search failed. Try again in a moment.")),
      );
    }, 250);
    return () => clearTimeout(t);
  }, [q]);

  const runs = (found?.results ?? []).filter((r) => r.kind === "run").slice(0, PER_GROUP);
  const addons = (found?.results ?? []).filter((r) => r.kind === "addon").slice(0, PER_GROUP);
  const flat = [...runs, ...addons];
  const all = `/search?q=${encodeURIComponent(q.trim())}`;
  const shown = open && q.trim() !== "" && (found !== null || failed !== "");
  const total = found?.results.length ?? 0;

  function go(href: string) {
    setOpen(false);
    router.push(href);
  }

  function onKey(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setActive((a) => Math.min(flat.length, a + 1)); // the last stop is "Show all results"
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(-1, a - 1));
    } else if (e.key === "Enter" && q.trim()) {
      e.preventDefault();
      go(active >= 0 && active < flat.length ? resultHref(flat[active]!) : all);
    } else if (e.key === "Escape") {
      if (open) e.stopPropagation();
      setOpen(false);
      setActive(-1);
    }
  }

  const option = (r: SearchResult, i: number) => (
    <li
      key={`${r.kind}-${r.kind === "run" ? r.job : r.app}`}
      id={`${id}-o${i}`}
      role="option"
      aria-selected={active === i}
      onMouseDown={(e) => e.preventDefault()}
      onClick={() => go(resultHref(r))}
      className={cn("cursor-pointer rounded-md px-2 py-1.5", active === i && "bg-surface-2 outline-2 outline-focus")}
    >
      <span className="block text-sm font-medium break-all">{resultTitle(r)}</span>
      <span className="block text-[13px] break-all text-muted">{resultDetail(r)}</span>
    </li>
  );

  return (
    <div className="relative w-full max-w-md">
      <label htmlFor={`${id}-input`} className="sr-only">
        Search runs and add-ons
      </label>
      <SearchIcon aria-hidden className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-muted" />
      <input
        ref={ref}
        id={`${id}-input`}
        type="search"
        role="combobox"
        aria-expanded={shown}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        aria-activedescendant={shown && active >= 0 ? `${id}-o${active}` : undefined}
        aria-describedby={`${id}-keys`}
        autoComplete="off"
        maxLength={100}
        value={q}
        placeholder="Search runs and add-ons…"
        onChange={(e) => (setQ(e.target.value), setOpen(true))}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKey}
        className="h-9 w-full rounded-full border border-line-strong bg-surface-2 pr-14 pl-9 text-sm text-fg placeholder:text-subtle focus-visible:ring-2 focus-visible:ring-focus focus-visible:outline-none"
      />
      <kbd aria-hidden className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 rounded border border-line px-1 text-[11px] text-muted">
        Ctrl K
      </kbd>
      <span id={`${id}-keys`} className="sr-only">
        Shortcut Control K. Arrow keys move through the results, Enter opens one.
      </span>
      <div aria-live="polite" className="sr-only">
        {shown && (failed ? failed : total ? `${total} ${total === 1 ? "result" : "results"}${found?.truncated ? ", more not shown" : ""}` : emptyText(q.trim()))}
      </div>
      {shown && (
        <div className="glass-strong absolute top-full right-0 left-0 z-40 mt-2 max-h-[70vh] overflow-auto rounded-xl p-2 shadow-2xl">
          <ul id={`${id}-list`} role="listbox" aria-label="Search results" className="grid gap-1">
            {failed && <li className="px-2 text-sm text-bad" role="presentation">{failed}</li>}
            {!failed && total === 0 && (
              <li className="px-2 text-sm text-muted" role="presentation">
                {emptyText(q.trim())}
              </li>
            )}
            {runs.length > 0 && (
              <li role="presentation" className="px-2 pt-1 text-[12px] font-semibold tracking-wide text-muted uppercase">
                Runs
              </li>
            )}
            {runs.map((r, i) => option(r, i))}
            {addons.length > 0 && (
              <li role="presentation" className="px-2 pt-1 text-[12px] font-semibold tracking-wide text-muted uppercase">
                Add-ons
              </li>
            )}
            {addons.map((r, i) => option(r, runs.length + i))}
            {total > 0 && (
              <li
                id={`${id}-o${flat.length}`}
                role="option"
                aria-selected={active === flat.length}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => go(all)}
                className={cn("cursor-pointer rounded-md px-2 py-1.5 text-sm underline underline-offset-2", active === flat.length && "bg-surface-2 outline-2 outline-focus")}
              >
                Show all results
              </li>
            )}
          </ul>
        </div>
      )}
    </div>
  );
});
