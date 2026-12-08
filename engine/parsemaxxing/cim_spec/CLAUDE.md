# cim_spec rules

Root [CLAUDE.md](../../../CLAUDE.md) and [engine/CLAUDE.md](../../CLAUDE.md) apply. Design 7.16.

- CIM definitions come only from an uploaded `Splunk_SA_CIM` package or an environment's `datamodel/model`, normalized by
  `library.normalize_model`. A model never writes or chooses required fields, expected values or tags.
- Packages are read in memory through `tools/safe_tar.read_members` with `root="Splunk_SA_CIM"`; never extract, import or run
  anything from them. Every new refusal rule gets a hostile-package test in `engine/tests/cim_spec/`.
- Model, dataset and field names are pattern-checked at normalization because they reach SPL (`datamodel_rows`) and prompts.
- `fit.py` is code only: value shapes decide; source field names only break ties. A change to the score must keep the
  format fixtures ranking their expected model first and the no-fit fixtures below `cim.min_fit`.
- Never commit a real package or real model JSON; tests build synthetic ones (`tests/cim_spec/cim_builders.py`,
  `tests/cim_helpers.py`).
