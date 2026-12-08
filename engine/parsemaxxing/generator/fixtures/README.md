# generator/fixtures

Committed synthetic sample logs, truth manifests and expected .tgz outputs used by tests and `make first-run`. Synthetic only: never real logs, hostnames, IPs or company names. This is the only place where *.log and *.tgz are tracked.

`formats/` (Phase 17c): 27 fixtures for the format matrix, each with a `.manifest.json`, including the hostile ones (XXE to a file and to a URL, billion laughs, injection inside a CEF extension and an XML element, escaped delimiters, repeated header lines, misleading field names) and two no-fit logs. Do not edit them by hand: change `generator/formats.py` and run `python -m parsemaxxing.generator.formats`. The list per format is in [docs/formats.md](../../../../docs/formats.md).
