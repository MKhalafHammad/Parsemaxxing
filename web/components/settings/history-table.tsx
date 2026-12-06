import { label as fieldLabel } from "@/components/settings/group-form";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import type { HistoryRow } from "@/lib/api";
import { when } from "@/lib/utils";

const text = (v: unknown) => (v === null || v === undefined ? "Not set" : typeof v === "string" ? v : JSON.stringify(v));

/** Settings changes, newest first; secret changes show only that they happened. */
export function HistoryTable({ rows, label }: { rows: HistoryRow[]; label: string }) {
  return (
    <Table aria-label={label}>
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
            <Td>{r.environment ? <span className="font-mono">{r.environment}{r.client && ` / ${r.client}`}</span> : "Platform"}</Td>
            <Td>
              {fieldLabel(r.field)} <span className="font-mono text-[13px] break-all text-muted">({r.group}.{r.field})</span>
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
  );
}
