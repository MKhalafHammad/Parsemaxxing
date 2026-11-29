"use client";

import { Hand, ListChecks } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { AdminOnly, useSession } from "@/components/auth/session";
import { NeedsYouList, useNeedsYou } from "@/components/shell/needs-you";
import { SetupChecklist } from "@/components/setup/checklist";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { StatusBadge } from "@/components/ui/status";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, type Job, type SetupStatus } from "@/lib/api";
import { when } from "@/lib/utils";

/** Overview: what needs attention, the setup checklist until it is done, and recent runs. */
export default function Overview() {
  const { isAdmin } = useSession();
  const { data: needs, error: needsError } = useNeedsYou();
  const [setup, setSetup] = useState<SetupStatus | null>(null);
  const [runs, setRuns] = useState<Job[] | null>(null);
  const [error, setError] = useState<string | Error>("");

  const loadSetup = () => api<SetupStatus>("/setup/status").then(setSetup, () => setSetup(null));
  useEffect(() => {
    loadSetup();
    api<Job[]>("/runs").then((r) => setRuns(r.slice(0, 10)), setError);
  }, []);

  const items = needs?.items ?? [];
  return (
    <div className="grid gap-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Overview</h1>
          <p className="text-sm text-muted">What needs attention now, and the latest runs.</p>
        </div>
        {isAdmin && setup && !setup.complete && (
          <Button asChild>
            <Link href="/setup/continue">Continue setup</Link>
          </Button>
        )}
      </div>

      <section id="needs-you" aria-labelledby="needs-title" className="glass grid gap-3 p-4">
        <h2 id="needs-title" className="flex items-center gap-2 text-base font-semibold">
          <Hand aria-hidden className="h-4 w-4 text-warn" /> {isAdmin ? "Needs you" : "Waiting on an admin"}
          <span className="text-sm font-normal text-muted">({items.length})</span>
        </h2>
        {needs === null ? (
          needsError ? (
            <p role="alert" className="text-sm text-bad">
              Couldn&apos;t load what needs you. It will try again shortly.
            </p>
          ) : (
            <p aria-busy="true" className="text-sm text-muted">
              Loading…
            </p>
          )
        ) : items.length === 0 ? (
          <p className="text-sm text-muted">{isAdmin ? "Nothing needs you." : "Nothing is waiting on an admin."}</p>
        ) : (
          <NeedsYouList items={items} admin={isAdmin} />
        )}
      </section>

      {setup && !setup.complete && (
        <section aria-labelledby="setup-title" className="glass grid gap-3 p-4">
          <h2 id="setup-title" className="flex items-center gap-2 text-base font-semibold">
            <ListChecks aria-hidden className="h-4 w-4" /> Setup checklist
          </h2>
          {isAdmin ? (
            <SetupChecklist items={setup.items} onRetry={loadSetup} />
          ) : (
            <p className="text-sm text-muted">Setup isn&apos;t finished. An admin is completing it; runs start once the LLM provider and sandbox pass their tests.</p>
          )}
        </section>
      )}

      <section aria-labelledby="recent-title" className="glass overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
          <h2 id="recent-title" className="text-base font-semibold">
            Recent runs
          </h2>
          <Link href="/runs" className="text-sm underline underline-offset-2">
            Open the runs board
          </Link>
        </div>
        {error ? (
          <p role="alert" className="p-4 text-sm text-bad">
            <ErrorText error={error} />
          </p>
        ) : runs === null ? (
          <p aria-busy="true" className="p-4 text-sm text-muted">
            Loading…
          </p>
        ) : runs.length === 0 ? (
          <div className="flex flex-wrap items-center gap-3 p-4 text-sm text-muted">
            {isAdmin ? "No runs yet. A run turns sample logs into a tested add-on." : "No runs yet. An admin starts runs."}
            <AdminOnly>
              <Button asChild size="sm" variant="outline">
                <Link href="/runs">Start your first run</Link>
              </Button>
            </AdminOnly>
          </div>
        ) : (
          <Table aria-label="Recent runs">
            <THead>
              <Tr>
                <Th scope="col" className="pl-4">Run ID</Th>
                <Th scope="col">Source</Th>
                <Th scope="col">Status</Th>
                <Th scope="col">Updated</Th>
              </Tr>
            </THead>
            <TBody>
              {runs.map((j) => (
                <Tr key={j.job}>
                  <Td className="pl-4">
                    <Link className="font-mono underline underline-offset-2" href={`/runs/${j.job}`}>
                      {j.job}
                    </Link>
                  </Td>
                  <Td className="font-mono text-[13px] break-all">{j.source_key}</Td>
                  <Td>
                    <StatusBadge status={j.status} />
                  </Td>
                  <Td className="whitespace-nowrap text-[13px] text-subtle">{when(j.updated_at)}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        )}
      </section>
    </div>
  );
}
