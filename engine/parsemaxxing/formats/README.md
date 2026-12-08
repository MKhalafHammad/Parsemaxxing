# formats

Log formats (design 7.17), code only.

- `detect.py`: `detect(raw: bytes) -> FormatHint(format, payload_format, encoding, header_lines, confidence, evidence)`. Cheap signatures over the first 1 MiB / 500 lines: XML declaration or repeated root element, W3C `#Fields:`, JSON per line, multi-line JSON, CEF and LEEF (alone or behind a syslog header, then `syslog_payload`), syslog RFC 3164/5424 with a JSON, key=value, CEF or LEEF payload, key=value, CSV and delimited (column counts through the CSV reader, header row and its repeats counted in `header_lines`), fixed-width, multi-line text, and the encoding from a BOM or byte patterns (UTF-8, UTF-16LE/BE, latin-1). The hint goes to the Profiler as data; it never decides.
- `safe.py`: `parse_xml` only through `defusedxml` (DTDs, entity declarations and external references refused, so XXE and entity expansion fail instead of fetching or expanding), `parse_json` (bracket depth checked on the text before parsing, default 64; size cap), `parse_csv` (size, row and field caps). Raises `UnsafeInput`.
- The per-format Validator rules live in `validator/formats.py`: header and directive lines are never events (CSV/delimited header rows and their repeats, W3C `#` lines), XML counts root elements, multi-line JSON counts top-level objects, values are compared after CEF/LEEF unescaping and XML entity decoding.

Pending Q20: no `INDEXED_EXTRACTIONS`, `TIMESTAMP_FIELDS` or `HEADER_FIELD_LINE_NUMBER` (the gate forbids them); CSV, W3C and delimited logs use search-time `REPORT-` with a `DELIMS`/`FIELDS` transform, header lines are indexed but excluded by the eventtype filter and by the Validator, no nullQueue.

Status: built in Phase 17c. See [docs/formats.md](../../../docs/formats.md) (docs) and [docs/design.md](../../../docs/design.md), section 7.17.
