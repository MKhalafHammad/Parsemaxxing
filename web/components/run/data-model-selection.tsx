"use client";

import { TriangleAlert } from "lucide-react";
import { useState } from "react";

import { Word } from "@/components/addons/parts";
import { Meter } from "@/components/ui/status";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import type { CategoryChoice, ChosenModel, CimSelection, KeyCheck } from "@/lib/api";

/** A disclosure button (aria-expanded) and its content, shown only when open. */
function Toggle({ show, hide, children }: { show: string; hide: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="grid gap-2">
      <button type="button" aria-expanded={open} className="w-fit text-sm underline underline-offset-2" onClick={() => setOpen(!open)}>
        {open ? hide : show}
      </button>
      {open && children}
    </div>
  );
}

function Warn({ children }: { children: React.ReactNode }) {
  return (
    <li className="flex items-start gap-1 text-sm">
      <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
      <span className="break-words">{children}</span>
    </li>
  );
}

const Mono = ({ children }: { children: React.ReactNode }) => <code className="rounded bg-surface-2 px-1 font-mono text-[13px] break-all">{children}</code>;
const anchor = (category: string) => `dm-${category.replace(/[^A-Za-z0-9_-]/g, "_")}`;

/** The choices code allowed but flagged: below the minimum fit with a reason citing unseen fields,
 * or a category the engine names in `flagged`. */
export function flaggedChoices(s: CimSelection | null | undefined): { c: CategoryChoice; m: ChosenModel }[] {
  if (!s?.reason_cites_unseen) return [];
  const minFit = s.min_fit ?? 0.5;
  const named = new Set((s.flagged ?? []).filter((f) => typeof f === "string"));
  return (s.categories ?? []).flatMap((c) => c.models.filter((m) => m.fit < minFit || named.has(c.category)).map((m) => ({ c, m })));
}

/** Approval report → "Data model selection" (screens-cim.md): summary first, evidence a click away. */
export function DataModelSelection({ selection }: { selection: CimSelection | null | undefined }) {
  const heading = (
    <h4 id="data-model-selection" tabIndex={-1} className="scroll-mt-4 text-sm font-semibold focus-visible:outline-none">
      Data model selection
    </h4>
  );
  if (!selection)
    return (
      <section aria-labelledby="data-model-selection" className="grid gap-2">
        {heading}
        <p className="text-sm text-muted">Data model selection wasn&apos;t recorded for this run (built before Phase 17c).</p>
      </section>
    );
  const s = selection;
  const cats = s.categories ?? [];
  const mapped = cats.filter((c) => c.models.length > 0);
  const noFit = cats.filter((c) => c.models.length === 0);
  const rejected = [...new Set(cats.flatMap((c) => c.rejected.map((r) => r.model)))];
  const minFit = s.min_fit ?? 0.5;
  const unseen = flaggedChoices(s);
  const unmapped = cats.flatMap((c) => c.unmapped.map((u) => ({ c, u })));
  const { source, version, environment } = s.catalog;
  const hashes = Object.entries(s.cim_definitions ?? {});
  const and = (xs: string[]) => (xs.length <= 1 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`);

  return (
    <section aria-labelledby="data-model-selection" className="grid gap-3">
      {heading}
      {unseen.length > 0 && (
        <div className="grid gap-1 rounded-md border-2 border-warn bg-warn-bg p-3 text-sm">
          <p className="flex items-center gap-2 font-semibold">
            <TriangleAlert aria-hidden className="h-4 w-4 shrink-0 text-warn" /> Check this choice before approving
          </p>
          <ul aria-label="Choices code flagged" className="grid gap-1">
            {unseen.map(({ c, m }) => (
              <li key={`u-${c.category}-${m.model}`} className="break-words">
                The choice for {c.category} ({m.model}) cites fields the fit score could not see. Fit {m.fit.toFixed(2)} is below the minimum {minFit.toFixed(2)}; code allowed it and flags it for you.{" "}
                <a href={`#${anchor(c.category)}`} className="underline underline-offset-2">
                  Open {c.category}
                </a>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="grid gap-1 text-sm">
        {source === "library" ? (
          <p>Judged with Splunk_SA_CIM {version} (package definitions, from the library).</p>
        ) : source === "modified" ? (
          <p className="flex flex-wrap items-center gap-2">
            <Word word={`Splunk_SA_CIM ${version}, modified in ${environment ?? "the environment"}`} tone="warn" />
            Judged with Splunk_SA_CIM {version}, modified in {environment}.
          </p>
        ) : (
          <p className="flex flex-wrap items-center gap-2">
            <Word word="Bundled test catalog" tone="warn" />
            Judged with the bundled test catalog{s.warning ? `: ${s.warning}` : "."}
          </p>
        )}
        {s.blocked && <p className="text-warn">{s.blocked}</p>}
        {hashes.length > 0 && (
          <Toggle show="Show definition hashes" hide="Hide definition hashes">
            <ul className="grid gap-0.5 text-[13px]">
              {hashes.map(([m, h]) => (
                <li key={m}>
                  {m}: <Mono>{h}</Mono>
                </li>
              ))}
            </ul>
          </Toggle>
        )}
      </div>
      {cats.length > 0 && (
        <p className="text-sm">
          {mapped.length === 0
            ? "No CIM model fits these events. This add-on is built without CIM mapping."
            : `The CIM mapper mapped ${mapped.length} of ${cats.length} event ${cats.length === 1 ? "category" : "categories"}: ${mapped
                .map((c) => `${c.category} to ${c.models.map((m) => `${m.model} (${m.dataset})`).join(" and ")}`)
                .join(", ")}.${noFit.length ? ` ${and(noFit.map((c) => c.category))} ${noFit.length === 1 ? "has" : "have"} no CIM model.` : ""}${rejected.length ? ` It rejected ${and(rejected)}.` : ""}`}
        </p>
      )}
      {(s.reselected || unmapped.length > 0 || (s.warnings ?? []).length > 0) && (
        <ul aria-label="Flags" className="grid gap-1">
          {s.reselected && (
            <Warn>
              Selection was re-run once after the CIM checks.
              <Toggle show="Show why" hide="Hide why">
                <p className="text-[13px] whitespace-pre-wrap">{s.reselected.evidence}</p>
              </Toggle>
            </Warn>
          )}
          {unmapped.length > 0 && (
            <Warn>
              {unmapped.length} {unmapped.length === 1 ? "value isn't" : "values aren't"} mapped:{" "}
              {unmapped.map(({ c, u }, i) => (
                <span key={i}>
                  {i > 0 && ", "}
                  <a href={`#${anchor(c.category)}-values`} className="underline underline-offset-2">
                    <Mono>{u.value}</Mono> on <Mono>{u.cim_field}</Mono> ({u.events} events)
                  </a>
                </span>
              ))}
              .
            </Warn>
          )}
          {(s.warnings ?? []).map((w, i) => (
            <Warn key={`w-${i}`}>{w}</Warn>
          ))}
        </ul>
      )}
      {cats.map((c) => (
        <Category key={c.category} c={c} />
      ))}
    </section>
  );
}

function ModelRow({ c, m }: { c: CategoryChoice; m: ChosenModel }) {
  const text = `Fit ${m.fit.toFixed(2)}, ${m.required_matched} of ${m.required_total} required fields matched`;
  const sp = m.splunk;
  return (
    <div className="grid gap-3">
      <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] sm:items-end">
        <div className="grid gap-1">
          <p className="text-sm font-medium">
            {m.model} · {m.dataset}
          </p>
          <Meter label={`Fit of ${m.model} for ${c.category}`} value={Math.max(0, Math.min(1, m.fit))} max={1} text={text} tone="run" />
        </div>
        <span>
          {sp === null ? (
            <Word word={`CIM checks not run for ${m.model}`} tone="neutral" />
          ) : sp.passed === sp.in_source ? (
            <Word word={`CIM checks passed ${sp.passed} of ${sp.in_source}`} tone="good" />
          ) : (
            <Word word={`CIM checks failed: ${sp.passed} of ${sp.in_source} passed`} tone="bad" />
          )}
        </span>
      </div>
      <div className="grid gap-1 text-sm">
        <span className="text-muted">The CIM mapper&apos;s reason</span>
        <p className="break-words whitespace-pre-wrap">{m.reason}</p>
      </div>
      <Toggle show={`Show field plan (${m.fields.length} fields)`} hide="Hide field plan">
        <div className="overflow-x-auto">
          <Table>
            <caption className="sr-only">
              Field plan for {c.category}, {m.model}
            </caption>
            <THead>
              <Tr>
                <Th scope="col">CIM field</Th>
                <Th scope="col">Source field</Th>
                <Th scope="col">Values that prove it</Th>
                <Th scope="col">Value shape</Th>
                <Th scope="col">Required</Th>
              </Tr>
            </THead>
            <TBody>
              {m.fields.map((f) => (
                <Tr key={f.cim_field}>
                  <Th scope="row" className="font-mono font-normal text-fg">
                    {f.cim_field}
                  </Th>
                  <Td className={f.source_field ? "font-mono" : f.required ? "text-warn" : "text-muted"}>{f.source_field ?? "Not in the source"}</Td>
                  <Td>
                    <span className="flex flex-wrap gap-1">
                      {f.values.slice(0, 5).map((v, i) => (
                        <Mono key={`${i}-${v.value}`}>
                          {v.value}
                          {v.count !== null && v.count !== undefined ? ` (${v.count})` : ""}
                        </Mono>
                      ))}
                      {f.values.length > 5 && <span className="text-[13px] text-muted">+{f.values.length - 5} more</span>}
                    </span>
                  </Td>
                  <Td>{f.shape ?? ""}</Td>
                  <Td>{f.required ? "Required" : ""}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </div>
      </Toggle>
      {m.enums.length > 0 && (
        <div className="overflow-x-auto">
          <Table>
            <caption className="sr-only">
              Value mappings for {c.category}, {m.model}
            </caption>
            <THead>
              <Tr>
                <Th scope="col">CIM field</Th>
                <Th scope="col">Source values</Th>
                <Th scope="col">CIM value</Th>
                <Th scope="col">Events</Th>
              </Tr>
            </THead>
            <TBody>
              {m.enums.map((e, i) => (
                <Tr key={`${i}-${e.cim_field}-${e.cim_value}`}>
                  <Th scope="row" className="font-mono font-normal text-fg">
                    {e.cim_field}
                  </Th>
                  <Td className="font-mono break-all">{e.source_values.join(", ")}</Td>
                  <Td className="font-mono">{e.cim_value}</Td>
                  <Td>{e.events}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </div>
      )}
      {m.evidence.length > 0 && (
        <Toggle show="Show fit evidence" hide="Hide fit evidence">
          <ul className="grid gap-0.5 text-[13px]">
            {m.evidence.map((e, i) => (
              <li key={i} className="break-words">
                {e}
              </li>
            ))}
          </ul>
        </Toggle>
      )}
    </div>
  );
}

function Rejected({ c }: { c: CategoryChoice }) {
  const [all, setAll] = useState(false);
  if (!c.rejected.length) return null;
  const shown = all ? c.rejected : c.rejected.slice(0, 3);
  return (
    <div className="grid gap-1">
      <div className="overflow-x-auto">
        <Table>
          <caption className="text-left text-[13px] font-semibold text-muted">Rejected alternatives for {c.category}</caption>
          <THead>
            <Tr>
              <Th scope="col">Data model</Th>
              <Th scope="col">Fit</Th>
              <Th scope="col">Reason</Th>
            </Tr>
          </THead>
          <TBody>
            {shown.map((r, i) => (
              <Tr key={`${i}-${r.model}`}>
                <Th scope="row" className="font-normal text-fg">
                  {r.model}
                </Th>
                <Td className="tabular-nums">{r.fit === null ? "Not scored" : r.fit.toFixed(2)}</Td>
                <Td className="break-words">{r.reason}</Td>
              </Tr>
            ))}
          </TBody>
        </Table>
      </div>
      {c.rejected.length > 3 && (
        <button type="button" aria-expanded={all} className="w-fit text-sm underline underline-offset-2" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `+${c.rejected.length - 3} more`}
        </button>
      )}
    </div>
  );
}

function Category({ c }: { c: CategoryChoice }) {
  const id = anchor(c.category);
  return (
    <article aria-labelledby={id} className="grid gap-3 rounded-md border border-line p-3">
      <h5 id={id} className="text-sm font-semibold">
        {c.category}
      </h5>
      {c.models.length === 0 ? (
        <>
          <Word word="No CIM model fits" tone="neutral" />
          {c.no_fit_reason && <p className="text-sm break-words">{c.no_fit_reason}</p>}
          <p className="text-sm">{c.category} is built without CIM mapping: no eventtype or tags for it.</p>
        </>
      ) : (
        c.models.map((m) => <ModelRow key={`${m.model}-${m.dataset}`} c={c} m={m} />)
      )}
      {c.unmapped.length > 0 && (
        <ul id={`${id}-values`} aria-label={`Unmapped values in ${c.category}`} className="grid gap-1">
          {c.unmapped.map((u, i) => (
            <Warn key={i}>
              <Mono>{u.value}</Mono> ({u.events} events) isn&apos;t mapped to any <Mono>{u.cim_field}</Mono> value.
            </Warn>
          ))}
        </ul>
      )}
      <Rejected c={c} />
    </article>
  );
}

/** "Settings key check" for "How it was validated": skipped is a warning, never a pass. */
export function KeyCheckRow({ check }: { check: KeyCheck | undefined }) {
  if (!check) return null;
  return (
    <dl aria-label="How it was validated" className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
      <dt className="text-subtle">Settings key check</dt>
      <dd>
        {check.skipped ? (
          <Word word={`Skipped: no spec bundle for Splunk ${check.splunk_version ?? "unknown"}`} tone="warn" />
        ) : (
          <span>
            Checked against Splunk {check.splunk_version}: {check.unknown.length} unknown, {check.deprecated.length} deprecated
            {check.deprecated.length > 0 && <> ({check.deprecated.join("; ")})</>}
          </span>
        )}
      </dd>
    </dl>
  );
}
