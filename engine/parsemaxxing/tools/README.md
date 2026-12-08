# tools

Splunk client (splunk-sdk, scoped tokens), the read-only search guard behind run_search, and test_regex (Python regex package).

Status: built: `splunk_client.py` (deploy, ingest, searches, app versions), `search_guard.py` (the read-only search guard; `check_pipeline` is shared with the tenant base search in `environments/tenant.py`), `regex_test.py` (test_regex) and `probes/` (Phase 1 lab probes; the supported-version and CIM table comes from `environments/versions.py`; see [docs/lab-findings.md](../../../docs/lab-findings.md)). See [docs/design.md](../../../docs/design.md), section "Tools per agent".

Phase 17c: `safe_tar.py` (`read_members`: in-memory reading of selected tar members; links, devices, unsafe paths, member and size caps and an optional single top folder refuse the whole archive; used by the CIM library and spec bundles). `splunk_client.py` adds `installed_cim_version()` and `datamodels()` (read token; an unreadable definition is `None`, pending Q21), `install_cim(path, sha256_expected=None)` (deploy token, sandbox client only, file in the packages folder, re-read as an accepted CIM package), `field_summary(..., maxvals=)` for the fit score, and `datamodel_rows(..., catalog=)` for any model of the run's catalog.
