-- Phase 15: the app shell reads which migrations are applied (About) and the newest audit row of
-- a kind (setup checklist: last LLM or Splunk test, KEK backup acknowledgement, integrity check).

-- Read-only: the engine lists applied migrations; only the owner applies them.
GRANT SELECT ON schema_migrations TO parsemaxxing_app;

-- "Newest auth_events row of this event" (and the /audit?event= filter) without a full scan.
CREATE INDEX IF NOT EXISTS auth_events_event ON auth_events (event, id);
