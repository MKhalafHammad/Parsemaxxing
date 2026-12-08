# agents

Agents, one module each: profiler, index_time, extraction, cim_mapper (plus router and drift_analyst). Each has a prompt and a Pydantic output schema; none can deploy or write files.

Status: built: `llm.py` (prompt helpers; the client is in `../llm/`), `profiler.py`, `index_time.py`, `extraction.py`, `cim_mapper.py`. Router and Drift Analyst planned (stretch). See [docs/design.md](../../../docs/design.md), section "AI agent architecture".

Phase 17c (design 7.16, 7.17):
- `profiler.profile(..., format_hint=None, models=None)`: code's format hint (`formats.detect`, as a dict) and the run's CIM model names go in as delimited data. `LogProfile.format` covers the 7.17 formats, with `payload_format`, `encoding`, `header_lines`, `time_source` and `format_evidence` (the Profiler's reason, required when it disagrees with the hint); `FieldInfo.meaning` is each field's likely meaning from its values. All new fields have defaults so stored profiles still load. `cim_targets` is filtered to the given model names.
- `profiler.cross_check(profile, hint) -> str | None`: code, no AI. The format, payload, encoding and header-line differences, shown in profile review.
- `cim_mapper.select(llm, profile, candidates_text, profiles_text, model_summaries, history) -> Selection`: the mapper's first step, choosing models and datasets per event category with a field-level plan, enum mappings, reason and rejected alternatives, or "no CIM model fits". Code bounds it (`cim_spec.fit.check_selection`); Splunk's CIM checks judge it.
- `cim_mapper.propose(..., summaries, ...)`: the chosen models' definitions as text from the run's catalog. A list of model names still reads the bundled spec (v1 callers). `EventType.model` is a free string; code validates it against the catalog.
