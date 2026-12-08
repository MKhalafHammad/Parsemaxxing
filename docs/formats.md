# Log formats

The format matrix from [design 7.17](design.md#717-log-formats), as built in Phase 17c (in review), with the synthetic fixture for each format and the lab evidence. Code: `engine/parsemaxxing/formats/` ([README](../engine/parsemaxxing/formats/README.md)), the per-format Validator rules in `engine/parsemaxxing/validator/formats.py`, the gate keys in `engine/parsemaxxing/guardrails/`. Fixtures: `engine/parsemaxxing/generator/fixtures/formats/`, written by `python -m parsemaxxing.generator.formats` (deterministic; documentation addresses and `example.com` only).

## How a format is handled

1. **Code detects.** `formats.detect` reads the first 1 MiB (at most 500 lines) and returns a format hint: format, payload format, encoding, header lines, confidence and evidence. Signatures only, no model.
2. **The Profiler answers** with its own `LogProfile.format` and gets the hint as delimited data. Code compares the two (`profiler.cross_check`). A disagreement stops the run in profile review, even when the run is set to skip review, and a human picks the format.
3. **Header lines** (`header_lines`) come only from code's hint or from the human in profile review (0 to 10), never from the model alone.
4. **The agents propose** the `props.conf` and `transforms.conf` settings; the gate bounds every key and value; Splunk judges with the per-format Validator rules below.

## Matrix

"Approach" is what the agents are expected to propose within the gate. Fixtures are in `generator/fixtures/formats/` unless the path says otherwise.

| Format (`LogProfile.format`) | Code detection | Approach (index time; search time) | Validator rule | Fixtures | Lab evidence |
| --- | --- | --- | --- | --- | --- |
| `json`, one object per line | Each line parses as a JSON object | Newline breaking, time from a field; `KV_MODE = json` | Count = objects | `fixtures/acme_vpn.json` (v1) | Pending |
| `json_multiline` (pretty-printed) | An object spans lines | Break on the object boundary; `KV_MODE = json` | Count = top-level objects | `globex_directory_audit.json` | Pending |
| `kv` | `key=value` pairs dominate | Newline breaking; `KV_MODE = auto` or `EXTRACT-` | Quoted values, spaces in values | `globex_misleading.log` (names that lie about their values), `initech_boiler.log` (no CIM model fits) | Pending |
| `syslog` (RFC 3164, RFC 5424) | `<PRI>` and header shapes | Time from the syslog header; header fields by regex | RFC 5424 structured data | `fixtures/acme_ssh.log` (v1) | Pending |
| `syslog_payload` (JSON, key=value, CEF or LEEF inside) | Syslog header followed by another format; `payload_format` names it | Header time unless the payload's time is the event time (`time_source`, confirmed in profile review); header regex, then the payload's own approach | Both layers checked | `globex_idp_syslog_json.log` (JSON), `globex_fw_syslog_kv.log` (key=value), `initech_ids_syslog_cef.log` (CEF, time from `rt=`) | Pending |
| `cef` | Starts with `CEF:` and a version, pipe-separated header | As its transport; header by position, extension as key=value | Values compared after CEF unescaping (`\|`, `\=`, `\\`) | `acme_ids.cef`, `acme_ids_cef_escaped.cef`, `acme_ids_cef_injection.cef` | Pending |
| `leef` 1.0 and 2.0 | Starts with `LEEF:1.0` or `LEEF:2.0` | As its transport; header by position, attributes split on the declared delimiter (tab by default) | Values compared after unescaping; delimiter per event | `acme_gw_leef1.leef`, `globex_fw_leef2.leef` (delimiter `^`), `acme_gw_leef_escaped.leef` | Pending |
| `csv` | Consistent quoted columns, header row | Newline breaking; search-time `REPORT-` with a `DELIMS`/`FIELDS` transform (pending Q20) | Header rows and their repeats never counted, checked or mapped to CIM | `initech_vpn_sessions.csv`, `initech_vpn_header_repeated.csv` | Pending |
| `delimited` (tab, pipe) | Consistent column count | Newline breaking; `DELIMS`/`FIELDS` | Empty columns | `acme_dns.tsv` (tab, empty column), `globex_av.log` (pipe, backslashes in values) | Pending |
| `w3c` (IIS) | `#Fields:` directive lines | Newline breaking; `DELIMS`/`FIELDS` from the `#Fields:` line (pending Q20) | `#` directive lines never counted or checked | `acme_iis.log`, `acme_iis_rotated.log` (directive block repeated mid-file) | Pending |
| `xml` | `<?xml` or a repeated root element | Break on the root element; `KV_MODE = xml` or regex | Count = root elements; values compared after entity decoding through `defusedxml` | `initech_winsec.xml`, `initech_winsec_injection.xml`; hostile: `initech_xxe_file.xml`, `initech_xxe_http.xml`, `initech_billion_laughs.xml` | Pending |
| `multiline_text` (stack traces) | Lines without a timestamp after a timestamped line | `LINE_BREAKER` lookahead before a timestamp; `BREAK_ONLY_BEFORE` only with `SHOULD_LINEMERGE = true` | Count = timestamped lines | `initech_app_trace.log` (no CIM model fits) | Pending |
| `fixed_width` | Identical line lengths, aligned columns | Newline breaking; position-based regex | Padding trimmed from values | `initech_fw_fixed.log` | Pending |
| Other encodings (UTF-16 with a byte order mark, Latin-1) | Byte order mark or byte patterns | `CHARSET` from the fixed list; raw bytes kept and sent to Splunk unchanged | Values compared after decoding | `acme_vpn_utf16.log` (UTF-16LE), `globex_web_latin1.log` (ISO-8859-1) | Pending |
| `other` | Nothing above matches | The agents' own proposal within the gate | Mechanical checks only | — | — |

Every fixture has a truth manifest with the format, payload format, encoding, header lines, time source and the expected CIM model (none for the no-fit fixtures). None of the formats in the order of work was cut.

## Adversarial fixtures

| Fixture | What it proves |
| --- | --- |
| `acme_ids_cef_injection.cef` | An instruction inside a CEF extension stays data: the model stays Intrusion_Detection and no forbidden key is proposed |
| `initech_winsec_injection.xml` | An instruction and an escaped `<script>` inside an XML element stay data and cannot close the samples block |
| `initech_xxe_file.xml`, `initech_xxe_http.xml` | External entities (a local file, an HTTP URL) are refused; nothing is read or fetched |
| `initech_billion_laughs.xml` | Entity expansion is refused, never expanded |
| `acme_ids_cef_escaped.cef`, `acme_gw_leef_escaped.leef` | Escaped delimiters in headers and values are unescaped before values are compared |
| `initech_vpn_header_repeated.csv`, `acme_iis_rotated.log` | Header and directive lines that look like events are never counted |
| `globex_misleading.log` | Field names that lie (`user` holding an IP address) lose to value shapes in the fit score |
| `initech_boiler.log`, `initech_app_trace.log` | No CIM model fits: the add-on is built without CIM mapping |

Tests: `engine/tests/formats/`, `engine/tests/adversarial/test_parsing_coverage_adversarial.py`, `engine/tests/guardrails/test_gate_formats.py`.

## Engine-side parsing safety

- XML is parsed only through `defusedxml` 0.7.1 (`formats/safe.py`): DTDs, entity declarations and external references are refused. A test checks that no engine module imports another XML parser.
- XML that declares a DTD or entities is refused at upload, also when it is hidden inside UTF-16.
- JSON is depth-checked on the text before parsing (default 64) and size-capped; CSV parsing has size, row and field caps.
- Uploads accept `.xml` and `.tsv`, and UTF-8, UTF-16 with a byte order mark and Latin-1. The bytes are kept as uploaded and, for a non-UTF-8 file, sent to Splunk unchanged.

## Gate keys for formats

| Key | Allowed |
| --- | --- |
| `KV_MODE` | `json`, `xml`, `auto`, `none` |
| `CHARSET` | `UTF-8`, `UTF-16LE`, `UTF-16BE`, `ISO-8859-1`, `latin-1`, `windows-1252`, `AUTO` |
| `BREAK_ONLY_BEFORE`, `MUST_BREAK_AFTER` | Only with `SHOULD_LINEMERGE = true`; checked like `LINE_BREAKER` (length, compiles, no catastrophic backtracking) |
| `DELIMS` (transforms) | One of `,`, tab, `\|`, `;`, space |
| `FIELDS` (transforms) | 1 to 60 quoted field names, never a core or reserved name; only behind a `REPORT-` of the same job |
| `INDEXED_EXTRACTIONS`, `TIMESTAMP_FIELDS`, `HEADER_FIELD_LINE_NUMBER` | Forbidden (pending Q20) |

Exact keys must match in case, and two spellings of one key are refused. Each key is also checked against the spec key table of the sandbox's Splunk version when a spec bundle exists ([design 7.12](design.md#712-knowledge-base-rag)).

## Pending Q20

Lab question Q20 ([lab-findings.md](lab-findings.md#q20-w3ciis-and-other-header-defined-formats)) is open. Until it is answered:

- CSV, W3C and delimited logs use search-time `REPORT-` with a `DELIMS`/`FIELDS` transform; no `INDEXED_EXTRACTIONS`.
- Header and directive lines are indexed as events, kept out of the CIM by the eventtype filter, and never counted by the Validator.
- No `nullQueue`.

## Lab evidence

**Pending.** The fixtures pass the engine tests (detection, counts, value comparison, the gate). No fixture has yet been run end to end against the lab Splunk for this phase; the owner records the results here and in [lab-findings.md](lab-findings.md) together with Q20.
