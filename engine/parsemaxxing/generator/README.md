# generator

Synthetic log generator that also writes the truth manifest: event count, true epochs and true field values.

Status: built: `synth.py` (JSON, key=value, syslog, CSV) and its fixtures; since Phase 17c `formats.py`, one fixture per format of design 7.17 plus adversarial variants, written to `fixtures/formats/` by `python -m parsemaxxing.generator.formats` (deterministic: the same seed gives the same bytes). Its manifests add `format`, `payload_format`, `encoding`, `header_lines`, `time_source` and `expected_model` (null when no CIM model fits). See [docs/design.md](../../../docs/design.md), sections "Uploads" and 7.17, and [docs/formats.md](../../../docs/formats.md).
