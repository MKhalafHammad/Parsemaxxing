-- Phase 17: customers, environments, nodes and their credentials (design 7.1, 7.5).
-- Tokens never live here: a credential row holds only the id of its vault secret, which sits in
-- the node's own environment scope (or the node's client scope in a shared environment).

CREATE TABLE IF NOT EXISTS customers (
    -- also a settings and vault scope name, hence the first character
    id                     text PRIMARY KEY CHECK (id ~ '^[a-z0-9][a-z0-9-]{1,31}$'),
    name                   text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    sample_retention_days  integer NOT NULL DEFAULT 30 CHECK (sample_retention_days BETWEEN 0 AND 30),
    version                integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by             text NOT NULL,
    updated_by             text NOT NULL,
    created_at             timestamptz NOT NULL DEFAULT now(),
    updated_at             timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS environments (
    -- `new` and `customers` are UI routes under /environments
    id               text PRIMARY KEY CHECK (id ~ '^[a-z0-9][a-z0-9_-]{0,62}$'
                                         AND id NOT IN ('new', 'customers')),
    name             text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    kind             text NOT NULL CHECK (kind IN ('sandbox', 'production')),
    model            text CHECK (model IN ('dedicated', 'msp_shared')),
    customer_id      text REFERENCES customers (id),
    sandbox_id       text REFERENCES environments (id),
    delivery_mode    text NOT NULL DEFAULT 'handoff' CHECK (delivery_mode IN ('handoff', 'managed')),
    connected        boolean NOT NULL DEFAULT true,
    splunk_version   text CHECK (splunk_version ~ '^[0-9]{1,3}(\.[0-9]{1,4}){1,3}$'),
    cim_version      text CHECK (cim_version ~ '^[0-9]{1,3}(\.[0-9]{1,4}){1,3}$'),
    -- msp_shared: the index naming convention, exactly one <client> placeholder
    index_pattern    text CHECK (index_pattern ~ '^([a-z0-9][a-z0-9_*-]{0,39})?<client>[a-z0-9_*-]{0,40}$'),
    version_mismatch_blocking boolean NOT NULL DEFAULT false,
    version          integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by       text NOT NULL,
    updated_by       text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CHECK ((kind = 'sandbox') = (model IS NULL)),
    CHECK (coalesce(model = 'dedicated', false) = (customer_id IS NOT NULL)),
    CHECK ((kind = 'production') = (sandbox_id IS NOT NULL)),
    CHECK (coalesce(model = 'msp_shared', false) = (index_pattern IS NOT NULL)),
    CHECK (sandbox_id IS NULL OR sandbox_id <> id)
);

-- The v1 sandbox keeps its id: settings rows and vault secrets already use the scope `lab`.
-- Its one node is virtual, read from the `splunk` settings group at that scope.
INSERT INTO environments (id, name, kind, delivery_mode, created_by, updated_by)
VALUES ('lab', 'lab', 'sandbox', 'managed', 'migration', 'migration')
ON CONFLICT (id) DO NOTHING;

-- msp_shared only: the environment's clients and the index exceptions of each.
CREATE TABLE IF NOT EXISTS environment_customers (
    environment_id  text NOT NULL REFERENCES environments (id) ON DELETE CASCADE,
    customer_id     text NOT NULL REFERENCES customers (id),
    exceptions      text[] NOT NULL DEFAULT '{}' CHECK (cardinality(exceptions) <= 200),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (environment_id, customer_id)
);

CREATE TABLE IF NOT EXISTS nodes (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    environment_id   text NOT NULL REFERENCES environments (id) ON DELETE CASCADE,
    host             text NOT NULL CHECK (host ~ '^[A-Za-z0-9.:_-]{1,253}$'),
    management_url   text CHECK (length(management_url) <= 300),
    roles            text[] NOT NULL CHECK (
        cardinality(roles) BETWEEN 1 AND 8
        AND roles <@ ARRAY['standalone', 'search_head', 'shc_deployer', 'shc_member',
                           'cluster_manager', 'indexer', 'heavy_forwarder', 'deployment_server']
    ),
    serves           text[] NOT NULL DEFAULT '{}' CHECK (
        serves <@ ARRAY['universal_forwarders', 'heavy_forwarders']
        AND (cardinality(serves) = 0 OR 'deployment_server' = ANY (roles))
    ),
    customer_id      text REFERENCES customers (id),
    ds_node_id       uuid,          -- an HF that is a client of a DS for HFs (same environment)
    verify_tls       boolean NOT NULL DEFAULT true,
    ca_secret_id     text,          -- vault id of the CA bundle, node's own scope
    last_check       jsonb,
    last_checked_at  timestamptz,
    splunk_version   text CHECK (length(splunk_version) <= 20),
    version          integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (environment_id, host),
    UNIQUE (environment_id, id),
    CHECK (ds_node_id IS NULL OR ds_node_id <> id),
    -- the DS must be in the same environment: never a node of another one
    FOREIGN KEY (environment_id, ds_node_id) REFERENCES nodes (environment_id, id)
);

CREATE TABLE IF NOT EXISTS credentials (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    node_id           uuid NOT NULL REFERENCES nodes (id) ON DELETE CASCADE,
    kind              text NOT NULL CHECK (kind IN ('search_token', 'deploy_token')),
    secret_id         text NOT NULL,   -- vault id, never the token
    expires_at        timestamptz,
    last_verified_at  timestamptz,
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (node_id, kind)
);

-- For whom, where and what a job runs. Existing jobs ran on the v1 sandbox.
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS customer_id text REFERENCES customers (id);
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS sandbox_id text NOT NULL DEFAULT 'lab'
    REFERENCES environments (id);
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'build'
    CHECK (kind IN ('build', 'update', 'drift', 'discovery'));
CREATE INDEX IF NOT EXISTS jobs_customer ON jobs (customer_id) WHERE customer_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS jobs_sandbox ON jobs (sandbox_id);

GRANT SELECT, INSERT, UPDATE, DELETE
    ON customers, environments, environment_customers, nodes, credentials TO parsemaxxing_app;
