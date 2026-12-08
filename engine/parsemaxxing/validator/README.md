# validator

Fixed SPL checks per stage (index-time, extraction, CIM), run through the Splunk SDK. Code only, no AI; it alone moves a run forward.

Status: built: `index_time.py`, `extraction.py`, `cim.py` (three-number CIM score), and `mechanical.py`, the checks for a log without a truth manifest: each `_time` equal to the time read by code from its own raw line, a human-stated zone when timestamps carry none, values exactly as written in their line, CIM anti-gaming, and, for parser updates, exact equality with production's own output. See [docs/design.md](../../../docs/design.md), section "Validation design".

Phase 17c: `formats.py` holds the per-format rules (header and directive lines never counted or checked as events, XML root elements and multi-line JSON objects counted, values compared after CEF/LEEF unescaping and XML entity decoding through defusedxml). The mechanical manifest carries `format` and `header_lines` (`manifest_for(text, name, fmt, header_lines)`); a file that cannot be counted safely fails the count check. `cim.py` and `mechanical.py` take an optional `catalog` (default: the bundled one).
