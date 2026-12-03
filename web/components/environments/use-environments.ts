"use client";

import { useCallback, useEffect, useState } from "react";

import { api, type Customer, type Environment } from "@/lib/api";

/** GET /environments and GET /customers together, with a reload (`init` must be a stable object). */
export function useEnvironments(init?: RequestInit) {
  const [envs, setEnvs] = useState<Environment[] | null>(null);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [error, setError] = useState<string | Error>("");
  const reload = useCallback(() => {
    Promise.all([api<{ environments: Environment[] }>("/environments", init), api<{ customers: Customer[] }>("/customers", init)]).then(([e, c]) => {
      setEnvs(e.environments);
      setCustomers(c.customers);
      setError("");
    }, setError);
  }, [init]);
  useEffect(reload, [reload]);
  return { envs, customers, error, reload };
}
