# tools

Splunk client (splunk-sdk, scoped tokens), the read-only search guard behind run_search, and test_regex (Python regex package).

Status: built: `splunk_client.py` (deploy, ingest, searches, app versions), `search_guard.py` (the read-only search guard; `check_pipeline` is shared with the tenant base search in `environments/tenant.py`), `regex_test.py` (test_regex) and `probes/` (Phase 1 lab probes; the supported-version and CIM table comes from `environments/versions.py`; see [docs/lab-findings.md](../../../docs/lab-findings.md)). See [docs/design.md](../../../docs/design.md), section "Tools per agent".
