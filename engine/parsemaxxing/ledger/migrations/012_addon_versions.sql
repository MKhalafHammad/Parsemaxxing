-- Add-on version control (design 7.15, Phase 17b). Versions stay immutable: the new metadata is
-- written only when a version is inserted (NULL for versions registered before 17b), and the
-- package bytes live in the write-once package store (ta_store/), keyed by SHA-256. Which store
-- keys belong to a version is its own insert-only table, so moving v1 packages into the store
-- never updates a version row.

ALTER TABLE ta_versions ADD COLUMN IF NOT EXISTS parent_version text NULL
    CHECK (parent_version ~ '^[0-9]+\.[0-9]+\.[0-9]+$');
ALTER TABLE ta_versions ADD COLUMN IF NOT EXISTS test_sha256 text NULL
    CHECK (test_sha256 ~ '^[0-9a-f]{64}$');
ALTER TABLE ta_versions ADD COLUMN IF NOT EXISTS changelog jsonb NULL;
ALTER TABLE ta_versions ADD COLUMN IF NOT EXISTS approved_by text NULL
    CHECK (char_length(approved_by) <= 200);

-- promoted: the installed package; tested: the approved test package it was derived from;
-- regression: the masked regression set (masked samples + manifest, never a real log line).
CREATE TABLE IF NOT EXISTS ta_artifacts (
    app         text NOT NULL,
    version     text NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('promoted', 'tested', 'regression')),
    sha256      text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    size        bigint NOT NULL CHECK (size >= 0),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app, version, kind),
    FOREIGN KEY (app, version) REFERENCES ta_versions (app, version)
);

DROP TRIGGER IF EXISTS ta_artifacts_no_update ON ta_artifacts;
CREATE TRIGGER ta_artifacts_no_update BEFORE UPDATE OR DELETE ON ta_artifacts
    FOR EACH ROW EXECUTE FUNCTION ledger_append_only();
DROP TRIGGER IF EXISTS ta_artifacts_no_truncate ON ta_artifacts;
CREATE TRIGGER ta_artifacts_no_truncate BEFORE TRUNCATE ON ta_artifacts
    FOR EACH STATEMENT EXECUTE FUNCTION ledger_append_only();

GRANT SELECT, INSERT ON ta_artifacts TO parsemaxxing_app;
