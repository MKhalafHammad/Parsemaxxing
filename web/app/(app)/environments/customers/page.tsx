"use client";

import Link from "next/link";
import { useState } from "react";

import { AdminOnly, useSession } from "@/components/auth/session";
import { CustomerDialog } from "@/components/environments/customer-dialog";
import { SectionHeader } from "@/components/environments/section";
import { useEnvironments } from "@/components/environments/use-environments";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { ErrorText } from "@/components/ui/error-text";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, type Customer } from "@/lib/api";
import { MODEL_WORD } from "@/lib/environments";

export default function CustomersPage() {
  const { isAdmin } = useSession();
  const { envs, customers, error, reload } = useEnvironments();
  const [editing, setEditing] = useState<Customer | "new" | null>(null);
  const [removing, setRemoving] = useState<Customer | null>(null);

  return (
    <div className="grid gap-6">
      <SectionHeader
        action={
          <AdminOnly>
            <Button onClick={() => setEditing("new")}>Add customer</Button>
          </AdminOnly>
        }
      />
      {error ? (
        <div role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
          <Button className="mt-2" size="sm" variant="outline" onClick={reload}>
            Try again
          </Button>
        </div>
      ) : envs === null ? (
        <p aria-busy="true" className="text-sm text-muted">
          Loading…
        </p>
      ) : customers.length === 0 ? (
        <p className="glass p-4 text-sm">
          {isAdmin ? "No customers yet. A customer owns dedicated environments or indexes on a shared one. Use Add customer." : "No customers yet. An admin adds them."}
        </p>
      ) : (
        <section aria-labelledby="customers-title" className="glass overflow-hidden">
          <h2 id="customers-title" className="border-b border-line px-4 py-3 text-base font-semibold">
            Customers
          </h2>
          <Table aria-label="Customers">
            <THead>
              <Tr>
                <Th scope="col" className="pl-4">Customer</Th>
                <Th scope="col">Environments</Th>
                <Th scope="col">Real-data retention</Th>
                <Th scope="col">Add-ons running</Th>
                {isAdmin && <Th scope="col">Actions</Th>}
              </Tr>
            </THead>
            <TBody>
              {[...customers]
                .sort((a, b) => a.name.localeCompare(b.name))
                .map((c) => {
                  const theirs = envs.filter((e) => e.customer_id === c.id || e.customers.includes(c.id));
                  return (
                    <Tr key={c.id}>
                      <Th scope="row" className="pl-4 font-normal text-fg">
                        <span className="block font-medium">{c.name}</span>
                        <span className="font-mono text-[13px] text-muted">{c.id}</span>
                      </Th>
                      <Td>
                        {theirs.length === 0 ? (
                          <span className="text-muted">None yet</span>
                        ) : (
                          <ul className="grid gap-1">
                            {theirs.map((e) => (
                              <li key={e.id}>
                                <Link href={`/environments/${e.id}/overview`} className="font-mono underline underline-offset-2">
                                  {e.name}
                                </Link>{" "}
                                <span className="text-muted">
                                  ({e.model ? MODEL_WORD[e.model] : e.kind}
                                  {e.model === "msp_shared" && e.index_pattern ? `, indexes ${e.index_pattern.replaceAll("<client>", c.id)}` : ""})
                                </span>
                              </li>
                            ))}
                          </ul>
                        )}
                      </Td>
                      <Td>{c.sample_retention_days} days</Td>
                      <Td className="text-muted">Planned (Phase 17b)</Td>
                      {isAdmin && (
                        <Td>
                          <span className="flex flex-wrap gap-2">
                            <Button size="sm" variant="outline" onClick={() => setEditing(c)}>
                              Edit…<span className="sr-only"> {c.name}</span>
                            </Button>
                            <Button size="sm" variant="outline" onClick={() => setRemoving(c)}>
                              Remove…<span className="sr-only"> {c.name}</span>
                            </Button>
                          </span>
                        </Td>
                      )}
                    </Tr>
                  );
                })}
            </TBody>
          </Table>
        </section>
      )}
      <CustomerDialog customer={editing} onClose={() => setEditing(null)} onSaved={reload} />
      <Confirm
        open={removing !== null}
        onClose={() => setRemoving(null)}
        title={`Remove customer ${removing?.name ?? ""}?`}
        confirm="Remove customer"
        destructive
        onConfirm={async () => {
          await api(`/customers/${removing!.id}`, { method: "DELETE" });
          reload();
        }}
      >
        <p className="text-sm">Removes the customer and its data policy. It is refused while an environment or a run uses this customer.</p>
      </Confirm>
    </div>
  );
}
