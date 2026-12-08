-- Phase 17c: the CIM library, each environment's CIM state, and spec bundles (design 7.16,
-- 7.12 "Spec bundles"). Uploaded packages and bundles are write-once: their rows are
-- insert-only (triggers refuse UPDATE, DELETE and TRUNCATE, like 012) and the CIM package bytes
-- live in the write-once package store (ta_store/), keyed by SHA-256. An environment's CIM state
-- is what was last read from it, so it is replaced on every refresh.

CREATE TABLE IF NOT EXISTS cim_packages (
    version      text PRIMARY KEY CHECK (version ~ '^[0-9]{1,3}\.[0-9]{1,4}\.[0-9]{1,4}$'),
    sha256       text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    size         bigint NOT NULL CHECK (size >= 0),
    uploaded_by  text NOT NULL CHECK (char_length(uploaded_by) BETWEEN 1 AND 200),
    uploaded_at  timestamptz NOT NULL DEFAULT now(),
    models       integer NOT NULL CHECK (models BETWEEN 0 AND 200)
);

-- One normalized model per (CIM version, model); sha256 is the canonical definition hash.
CREATE TABLE IF NOT EXISTS cim_models (
    version     text NOT NULL REFERENCES cim_packages (version),
    model       text NOT NULL CHECK (model ~ '^[A-Za-z][A-Za-z0-9_]{0,99}$'),
    sha256      text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    definition  jsonb NOT NULL,
    PRIMARY KEY (version, model)
);

CREATE TABLE IF NOT EXISTS spec_bundles (
    version      text PRIMARY KEY CHECK (version ~ '^[0-9]{1,3}(\.[0-9]{1,4}){1,3}$'),
    sha256       text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    uploaded_by  text NOT NULL CHECK (char_length(uploaded_by) BETWEEN 1 AND 200),
    uploaded_at  timestamptz NOT NULL DEFAULT now(),
    source       text NOT NULL CHECK (source IN ('sandbox', 'upload')),
    keys         integer NOT NULL CHECK (keys BETWEEN 0 AND 50000)
);

CREATE TABLE IF NOT EXISTS spec_keys (
    version        text NOT NULL REFERENCES spec_bundles (version),
    file           text NOT NULL CHECK (file ~ '^[a-z0-9_]{1,64}$'),
    stanza         text NOT NULL CHECK (char_length(stanza) <= 200),
    key            text NOT NULL CHECK (char_length(key) BETWEEN 1 AND 200),
    type           text NOT NULL DEFAULT '' CHECK (char_length(type) <= 500),
    default_value  text CHECK (char_length(default_value) <= 500),
    description    text NOT NULL DEFAULT '' CHECK (char_length(description) <= 4200),
    deprecated     boolean NOT NULL DEFAULT false,
    PRIMARY KEY (version, file, stanza, key)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['cim_packages', 'cim_models', 'spec_bundles', 'spec_keys'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I', t || '_no_update', t);
        EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON %I FOR EACH ROW '
                       'EXECUTE FUNCTION ledger_append_only()', t || '_no_update', t);
        EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I', t || '_no_truncate', t);
        EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON %I FOR EACH STATEMENT '
                       'EXECUTE FUNCTION ledger_append_only()', t || '_no_truncate', t);
    END LOOP;
END $$;

-- What was last read from (or entered for) an environment. installed_version NULL with no
-- read_error after a REST read means Splunk_SA_CIM is not installed there.
CREATE TABLE IF NOT EXISTS env_cim (
    environment        text PRIMARY KEY REFERENCES environments (id) ON DELETE CASCADE,
    installed_version  text CHECK (installed_version ~ '^[0-9]{1,3}\.[0-9]{1,4}\.[0-9]{1,4}$'),
    read_at            timestamptz,
    source             text NOT NULL CHECK (source IN ('rest', 'admin')),
    use_modified       boolean NOT NULL DEFAULT false,
    read_error         text CHECK (char_length(read_error) <= 300),
    updated_by         text CHECK (char_length(updated_by) BETWEEN 1 AND 200),
    updated_at         timestamptz NOT NULL DEFAULT now()
);

-- The data model definitions read from an environment (normalized like the package's).
-- sha256 and definition NULL: the definition could not be read (pending Q21), never "same".
CREATE TABLE IF NOT EXISTS env_cim_models (
    environment  text NOT NULL REFERENCES environments (id) ON DELETE CASCADE,
    model        text NOT NULL CHECK (model ~ '^[A-Za-z][A-Za-z0-9_]{0,99}$'),
    sha256       text CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    definition   jsonb,
    read_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (environment, model),
    CHECK ((sha256 IS NULL) = (definition IS NULL))
);

-- The CIM version and the definition hash per model a job's CIM stage used.
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cim_version text
    CHECK (cim_version ~ '^[0-9]{1,3}(\.[0-9]{1,4}){1,3}$');
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cim_definitions jsonb;

-- Platform events (installing CIM on a sandbox, design 7.16) belong to no job: they are ledger
-- rows with no job_id, in the same hash chain (the row hash covers a NULL job_id as JSON null).
ALTER TABLE ledger ALTER COLUMN job_id DROP NOT NULL;
-- Only the named platform events may lack a job (exactly Store.PLATFORM_EVENTS).
ALTER TABLE ledger DROP CONSTRAINT IF EXISTS ledger_platform_events;
ALTER TABLE ledger ADD CONSTRAINT ledger_platform_events
    CHECK (job_id IS NOT NULL OR event IN ('cim_installed', 'integrity_failed'));

-- `cim-library` and `spec-bundles` are UI routes under /environments too (Phase 17c).
ALTER TABLE environments DROP CONSTRAINT IF EXISTS environments_id_check;
ALTER TABLE environments ADD CONSTRAINT environments_id_check
    CHECK (id ~ '^[a-z0-9][a-z0-9_-]{0,62}$'
           AND id NOT IN ('new', 'customers', 'cim-library', 'spec-bundles'));

GRANT SELECT, INSERT ON cim_packages, cim_models, spec_bundles, spec_keys TO parsemaxxing_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON env_cim, env_cim_models TO parsemaxxing_app;
