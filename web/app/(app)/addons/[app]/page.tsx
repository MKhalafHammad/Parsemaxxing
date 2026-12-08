"use client";

import { CircleX, History, RotateCcw, Tag, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { usePathname, useParams, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { LabDialog } from "@/components/addons/dialogs";
import { LoadError, Loading, NotFound, useTitle } from "@/components/addons/page-states";
import { LegacyBadge, NotFiltered, Tree, Unavailable, VersionBadges, type TreeNode } from "@/components/addons/parts";
import { useAddon } from "@/components/addons/use-addon";
import { useDownload } from "@/components/addons/use-download";
import { AdminOnly } from "@/components/auth/session";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { ApiError } from "@/lib/api";
import { badges, brokenWord, cmpVersion, compareHref, day, focusH1, plural, segment, since, versionHref, type AddonEvent, type AddonVersion } from "@/lib/addons";
import { cn } from "@/lib/utils";

/** One event between versions, in words with an icon (null: not shown on the timeline). */
function eventLine(e: AddonEvent): { text: string; bad?: boolean; icon: typeof History } | null {
  const d = e.data;
  const by = typeof d.by === "string" ? ` by ${d.by}` : "";
  const to = String(d.to ?? "");
  switch (e.event) {
    case "reverted":
      return cmpVersion(to, String(d.from ?? to)) < 0 ? { text: `lab reverted to ${to}${by} · ${day(e.at)}`, icon: RotateCcw } : { text: `lab rolled forward to ${to}${by} · ${day(e.at)}`, icon: History };
    case "rolled_back":
      return { text: `lab rolled back to ${to} (v1 command) · ${day(e.at)}`, icon: RotateCcw };
    case "deprecated":
      return { text: `${d.version} deprecated${by}: ${d.reason ?? ""}`, icon: Tag };
    case "undeprecated":
      return { text: `Deprecation of ${d.version} removed${by}: ${d.reason ?? ""}`, icon: Tag };
    case "integrity_failed":
      return { text: `Integrity check failed for ${d.version} (${d.kind === "tested" ? "tested" : "promoted"} package)`, bad: true, icon: CircleX };
    default:
      return null;
  }
}

export default function AddonPage() {
  const { app: raw } = useParams<{ app: string }>();
  const app = segment(raw);
  const { state, error, reload } = useAddon(app);
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const dl = useDownload(app);
  const [labOpen, setLabOpen] = useState(false);
  const [said, setSaid] = useState("");
  const lineageView = params.get("view") === "lineage";
  useTitle(state ? app : null);

  if (error === "not found" || (error instanceof ApiError && error.status === 404))
    return <NotFound title="Add-on not found" message={`No add-on named ${app} is registered.`} href="/addons" back="Open Add-ons" />;
  if (error) return <LoadError error={error} what={`Couldn't load ${app}.`} retry={() => void reload()} />;
  if (!state) return <Loading text={`Loading ${app}…`} />;

  const { summary, versions, events, current, latest } = state;
  const failed = (v: AddonVersion) => dl.failed.includes(v.version);
  const latestV = versions[0];
  const got = since(events, current);
  const setView = (lineage: boolean) => {
    const q = new URLSearchParams(params.toString());
    if (lineage) q.set("view", "lineage");
    else q.delete("view");
    const s = q.toString();
    router.replace(`${pathname}${s ? `?${s}` : ""}`, { scroll: false });
  };

  // Timeline: versions newest first, with the shown events at their time.
  const shownEvents = events.map((e) => ({ e, line: eventLine(e) })).filter((x) => x.line);
  type Item = { at: string; v?: AddonVersion; e?: AddonEvent; line?: ReturnType<typeof eventLine> };
  const items: Item[] = [...versions.map((v): Item => ({ at: v.created_at, v })), ...shownEvents.map(({ e, line }): Item => ({ at: e.at, e, line }))].sort(
    (a, b) => new Date(b.at).getTime() - new Date(a.at).getTime() || (a.v && b.v ? cmpVersion(b.v.version, a.v.version) : 0),
  );

  // Lineage: roots have no parent (or a parent that isn't registered).
  const known = new Set(versions.map((v) => v.version));
  const node = (v: AddonVersion): TreeNode => {
    return {
      id: v.version,
      name: [v.version, ...badges(v, latest, failed(v)).map((b) => b.word)].join(", "),
      label: (
        <>
          <span className="font-mono">{v.version}</span>
          <VersionBadges v={v} latest={latest} failed={failed(v)} />
        </>
      ),
      children: versions
        .filter((c) => c.parent_version === v.version)
        .sort((a, b) => cmpVersion(a.version, b.version))
        .map(node),
    };
  };
  const roots = versions.filter((v) => !v.parent_version || !known.has(v.parent_version)).sort((a, b) => cmpVersion(a.version, b.version)).map(node);
  const branches = versions.some((v) => versions.filter((c) => c.parent_version === v.version).length > 1);

  return (
    <div className="grid gap-4">
      <div className="grid gap-1">
        <nav aria-label="Breadcrumb" className="text-[13px] text-muted">
          <Link href="/addons" className="underline underline-offset-2">
            Add-ons
          </Link>{" "}
          / <span className="font-mono">{app}</span>
        </nav>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h1 className="font-mono text-xl font-semibold break-all">{app}</h1>
          {summary?.legacy_name && <LegacyBadge />}
          <NotFiltered />
        </div>
        {summary && (
          <p className="text-sm">
            {summary.vendor} · {summary.product} · sourcetype <code className="font-mono">{summary.sourcetype}</code>
          </p>
        )}
        <p className="text-sm text-muted">
          Runs on lab: {current ?? "Not installed"} · Latest: {latest ?? "none"} · {plural(versions.length, "version")}
        </p>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          {versions.length > 1 ? (
            <Button asChild>
              <Link href={compareHref(app)}>Compare versions</Link>
            </Button>
          ) : (
            <Unavailable reason="Needs two versions">
              <Button>Compare versions</Button>
            </Unavailable>
          )}
        </div>
        <p role="status" className="text-sm text-good empty:hidden">
          {said || dl.status}
        </p>
        {dl.error && (
          <p role="alert" className="text-sm text-bad">
            <ErrorText error={dl.error} />
          </p>
        )}
      </div>

      <section aria-labelledby="where" className="glass grid gap-3 p-4">
        <h2 id="where" className="text-base font-semibold">
          Where it runs
        </h2>
        <Table>
          <caption className="sr-only">Where {app} runs</caption>
          <THead>
            <Tr>
              <Th scope="col">Environment</Th>
              <Th scope="col">Kind</Th>
              <Th scope="col">Version</Th>
              <Th scope="col">Since</Th>
              <Th scope="col">Action</Th>
            </Tr>
          </THead>
          <TBody>
            <Tr>
              <Th scope="row" className="font-mono font-normal text-fg">
                lab
              </Th>
              <Td>Sandbox · Standalone</Td>
              <Td>{current ?? "Not installed"}</Td>
              <Td>{got ? `${day(got.at)}, ${got.how}` : ""}</Td>
              <Td>
                {latestV && current === latestV.version ? (
                  "Up to date"
                ) : latestV ? (
                  <span className="flex flex-wrap items-center gap-2">
                    {current && (
                      <span className="inline-flex items-center gap-1 text-warn">
                        <TriangleAlert aria-hidden className="h-4 w-4" /> Newer version available: {latestV.version}
                      </span>
                    )}
                    <AdminOnly>
                      <Unavailable reason={brokenWord(latestV, failed(latestV))}>
                        <Button size="sm" variant="outline" onClick={() => setLabOpen(true)}>
                          {current ? `Roll lab forward to ${latestV.version}…` : `Install ${latestV.version} on lab…`}
                        </Button>
                      </Unavailable>
                    </AdminOnly>
                  </span>
                ) : null}
              </Td>
            </Tr>
          </TBody>
        </Table>
        <p className="text-[13px] text-muted">Production environments appear here when deployments arrive (Phase 18).</p>
      </section>

      <section aria-labelledby="versions" className="glass grid gap-3 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="versions" className="text-base font-semibold">
            Versions
          </h2>
          <div role="group" aria-label="View" className="flex gap-1">
            <Button size="sm" variant={lineageView ? "outline" : "default"} aria-pressed={!lineageView} onClick={() => setView(false)}>
              Timeline
            </Button>
            <Button size="sm" variant={lineageView ? "default" : "outline"} aria-pressed={lineageView} onClick={() => setView(true)}>
              Lineage tree
            </Button>
          </div>
        </div>
        {lineageView ? (
          <div className="grid gap-2">
            <Tree label={`Lineage of ${app}`} nodes={roots} onActivate={(v) => router.push(versionHref(app, v))} />
            {branches && <p className="text-[13px] text-muted">A branch means an update was made from an older version, usually after a revert. Every branch is kept.</p>}
          </div>
        ) : (
          <ol aria-label={`Versions of ${app}, newest first`} className="grid gap-2">
            {items.map((it) =>
              it.v ? (
                <TimelineVersion key={`v-${it.v.version}`} app={app} v={it.v} latest={latest} failed={failed(it.v)} onDownload={() => void dl.start(it.v!.version, "promoted", it.v!.sha256)} />
              ) : (
                <EventItem key={`e-${it.e!.id}`} line={it.line!} />
              ),
            )}
          </ol>
        )}
      </section>
      {latestV && (
        <LabDialog
          app={app}
          target={latestV}
          current={current}
          versions={versions}
          open={labOpen}
          onClose={() => (setLabOpen(false), void reload())}
          onIntegrity={() => void reload()}
          onDone={(m) => {
            setSaid(m);
            void reload();
            focusH1();
          }}
        />
      )}
    </div>
  );
}

function EventItem({ line }: { line: NonNullable<ReturnType<typeof eventLine>> }) {
  const Icon = line.icon;
  return (
    <li className={cn("flex items-center gap-2 pl-2 text-[13px]", line.bad ? "text-bad" : "text-muted")}>
      <Icon aria-hidden className="h-3.5 w-3.5 shrink-0" />
      <span className="break-words">{line.text}</span>
    </li>
  );
}

function TimelineVersion({ app, v, latest, failed, onDownload }: { app: string; v: AddonVersion; latest: string | null; failed: boolean; onDownload: () => void }) {
  const broken = brokenWord(v, failed);
  const summary = v.changelog?.summary;
  return (
    <li className="grid gap-1 rounded-xl border border-line p-3">
      <p className="flex flex-wrap items-center gap-2">
        <span className="font-mono font-semibold">{v.version}</span>
        <VersionBadges v={v} latest={latest} failed={failed} />
      </p>
      <p className="text-[13px] text-muted">
        {v.approved_by ? `Approved by ${v.approved_by}` : "Registered in v1 (approver not recorded)"} · {day(v.created_at)} · from run{" "}
        <Link href={`/runs/${v.job_id}`} className="font-mono underline underline-offset-2">
          {v.job_id}
        </Link>{" "}
        · {v.parent_version ? `patches ${v.parent_version}` : "first version"}
      </p>
      {v.regression !== "ready" && <p className="text-[13px] text-muted">Updates will need fresh samples.</p>}
      {summary && <p className="text-sm break-words">{summary === "first version" ? "First version." : summary}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Button asChild size="sm" variant="outline">
          <Link href={versionHref(app, v.version)}>View {v.version}</Link>
        </Button>
        {v.parent_version && (
          <Unavailable reason={broken}>
            <Button asChild size="sm" variant="outline">
              <Link href={compareHref(app, v.parent_version, v.version)}>Compare with {v.parent_version}</Link>
            </Button>
          </Unavailable>
        )}
        <Unavailable reason={broken}>
          <Button size="sm" variant="outline" onClick={onDownload}>
            Download {v.version}
          </Button>
        </Unavailable>
      </div>
    </li>
  );
}
