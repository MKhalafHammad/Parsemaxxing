"use client";

import { useCallback, useEffect, useState } from "react";

import { useSession } from "@/components/auth/session";
import { label, settingsGroups } from "@/components/settings/group-form";
import { SettingsHeader } from "@/components/settings/page-header";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { Label } from "@/components/ui/input";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, type HistoryRow, type SettingsGroupSchema } from "@/lib/api";
import { when } from "@/lib/utils";

const PAGE = 50;
const text = (v: unknown) => (v === null || v === undefined ? "Not set" : typeof v === "string" ? v : JSON.stringify(v));

export default function SettingsHistory() {
  const { isAdmin } = useSession();
  // Mounted only on the client (the shell waits for /auth/me), so the URL can seed the filter.
  const [group, setGroup] = useState(() => new URLSearchParams(window.location.search).get("group") ?? "");
  const [groups, setGroups] = useState<SettingsGroupSchema[]>([]);
  const [rows, setRows] = useState<HistoryRow[] | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState<string | Error>("");

  const load = useCallback(
    (before?: number) => {
      const q = new URLSearchParams({ all_scopes: "true", limit: String(PAGE) });
      if (group) q.set("group", group);
      if (before) q.set("before", String(before));
      api<HistoryRow[]>(`/settings/history?${q}`).then((r) => {
        setRows((old) => (before ? [...(old ?? []), ...r] : r));
        setMore(r.length === PAGE);
        setError("");
      }, setError);
    },
    [group],
  );
  useEffect(() => {
    settingsGroups().then(setGroups, () => setGroups([]));
  }, []);
  useEffect(() => {
    load();
    const url = new URL(window.location.href);
    if (group) url.searchParams.set("group", group);
    else url.searchParams.delete("group");
    window.history.replaceState(null, "", url);
  }, [group, load]);

  return (
    <div className="grid gap-6">
      <SettingsHeader title="Settings history" description="Every settings change, newest first. Secret values are never shown, only that they changed." />
      {!isAdmin && <p className="text-sm text-muted">Changes to sign-in, directory and vault settings are listed to admins only.</p>}
      <section aria-labelledby="history-title" className="glass overflow-hidden">
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3">
          <h2 id="history-title" className="text-base font-semibold">
            Changes
          </h2>
          <Label htmlFor="group-filter" className="ml-auto text-muted">
            Group
          </Label>
          <select id="group-filter" value={group} onChange={(e) => (setRows(null), setGroup(e.target.value))} className="h-9 rounded-md border border-line-strong bg-surface-solid px-2 text-sm">
            <option value="">All</option>
            {groups.map((g) => (
              <option key={g.group} value={g.group}>
                {g.group}
              </option>
            ))}
          </select>
        </div>
        {error ? (
          <p role="alert" className="p-4 text-sm text-bad">
            <ErrorText error={error} />
          </p>
        ) : rows === null ? (
          <p aria-busy="true" className="p-4 text-sm text-muted">
            Loading…
          </p>
        ) : rows.length === 0 ? (
          <p className="p-4 text-sm text-muted">
            {group ? "No changes in this group. " : "No settings have been changed yet. Every change is listed here."}
            {group && (
              <button type="button" className="underline underline-offset-2" onClick={() => (setRows(null), setGroup(""))}>
                Clear filters
              </button>
            )}
          </p>
        ) : (
          <Table aria-label="Settings history">
            <THead>
              <Tr>
                <Th scope="col" className="pl-4">Time</Th>
                <Th scope="col">By</Th>
                <Th scope="col">Scope</Th>
                <Th scope="col">Setting</Th>
                <Th scope="col">Change</Th>
                <Th scope="col">Before</Th>
                <Th scope="col">After</Th>
              </Tr>
            </THead>
            <TBody>
              {rows.map((r) => (
                <Tr key={r.id}>
                  <Td className="pl-4 whitespace-nowrap">{when(r.at, { absolute: true })}</Td>
                  <Td className="break-all">{r.actor}</Td>
                  <Td>{r.environment ? <span className="font-mono">{r.environment}</span> : "Platform"}</Td>
                  <Td>
                    {label(r.field)} <span className="font-mono text-[13px] break-all text-muted">({r.group}.{r.field})</span>
                  </Td>
                  <Td className="break-all">{r.action}</Td>
                  {r.redacted ? (
                    <Td colSpan={2} className="text-muted">
                      Secret changed (value not shown)
                    </Td>
                  ) : (
                    <>
                      <Td className="font-mono text-[13px] break-all">{text(r.old)}</Td>
                      <Td className="font-mono text-[13px] break-all">{text(r.new)}</Td>
                    </>
                  )}
                </Tr>
              ))}
            </TBody>
          </Table>
        )}
        {more && rows && (
          <div className="p-3">
            <Button variant="outline" size="sm" onClick={() => load(rows[rows.length - 1]!.id)}>
              Load older changes
            </Button>
          </div>
        )}
      </section>
    </div>
  );
}
