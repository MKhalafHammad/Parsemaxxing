-- Phase 16: LLM provider registry, per-agent assignments and model costs (design 7.6).
-- Keys never live here: a provider row holds only the id of its vault secret (platform scope).

CREATE TABLE IF NOT EXISTS llm_providers (
    -- 'default' is the read-only v1 provider from the `llm` settings group, never a row
    id              text PRIMARY KEY CHECK (id ~ '^[a-z0-9][a-z0-9_-]{0,62}$' AND id <> 'default'),
    config          jsonb NOT NULL CHECK (jsonb_typeof(config) = 'object'),  -- llm.Provider fields
    api_key_secret  uuid,             -- vault secret id, never the key itself
    probe           jsonb,            -- the last llm.ProbeResult; cleared when the endpoint changes
    version         integer NOT NULL DEFAULT 1 CHECK (version >= 1),  -- optimistic lock
    created_by      text NOT NULL,
    updated_by      text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- One row per assigned agent. The foreign keys refuse deleting a provider an agent uses.
CREATE TABLE IF NOT EXISTS llm_assignments (
    agent              text PRIMARY KEY CHECK (agent IN ('profiler', 'index_time', 'extraction',
                                                        'cim_mapper', 'router', 'drift_analyst')),
    primary_provider   text NOT NULL REFERENCES llm_providers (id),
    fallback_provider  text REFERENCES llm_providers (id),
    version            integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    updated_by         text NOT NULL,
    updated_at         timestamptz NOT NULL DEFAULT now(),
    CHECK (fallback_provider IS NULL OR fallback_provider <> primary_provider)
);

-- Model cost in US dollars, per job and per day across every provider (the cost caps).
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cost_usd numeric(16, 6) NOT NULL DEFAULT 0;
ALTER TABLE usage ADD COLUMN IF NOT EXISTS cost_usd numeric(16, 6) NOT NULL DEFAULT 0;

-- Budget hits of the last 7 days (GET /llm/usage) without scanning the ledger.
CREATE INDEX IF NOT EXISTS ledger_budget_at ON ledger (at)
    WHERE event = 'log' AND data->>'kind' = 'budget';

GRANT SELECT, INSERT, UPDATE, DELETE ON llm_providers TO parsemaxxing_app;
GRANT SELECT, INSERT, UPDATE ON llm_assignments TO parsemaxxing_app;
