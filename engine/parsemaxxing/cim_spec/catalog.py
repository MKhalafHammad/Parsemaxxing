"""A set of normalized CIM models for one CIM version: what the gate, the Validator and the fit
score read (design 7.16). Required fields are the root dataset's recommended fields; allowed
values are the expected values; tags come from the constraints. Code reads them; a model never
chooses them.
"""

import json
import re
from functools import cache
from pathlib import Path
from typing import Literal

from parsemaxxing.cim_spec.library import NOT_GROUP, Dataset, Field, Model, _build

SPEC = Path(__file__).parent / "cim_spec.json"
# A child dataset's own constraint `field="value"` (optionally OR other_field="value").
CHILD = re.compile(
    r'\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"?([A-Za-z0-9_.:-]+)"?'
    r'(?:\s+OR\s+[A-Za-z_][A-Za-z0-9_]*\s*=\s*"?\2"?)*\s*'
)
ANY = re.compile(r"\s*[A-Za-z_][A-Za-z0-9_]*\s*=\s*\*\s*")
# Only field and tag terms (no macros, subsearches or pipes) can be produced by an eventtype.
PLAIN_TERM = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\s*=\s*(?:"[A-Za-z0-9_.:*-]*"|[A-Za-z0-9_.:*-]+)')

# The CIM app's own index macro: environment configuration, not something an add-on produces.
INDEX_MACRO = re.compile(r"\(\s*`cim_[A-Za-z0-9_]+_indexes`\s*\)|`cim_[A-Za-z0-9_]+_indexes`")
TAG_TERM = re.compile(r'\btag\s*=\s*(?:"[A-Za-z0-9_:*-]*"|[A-Za-z0-9_:*-]+)')


class Catalog:
    def __init__(
        self,
        models: dict[str, Model],
        version: str,
        source: Literal["library", "bundled", "modified"],
    ):
        self._models = models
        self.version = version
        self.source = source

    def models(self) -> list[str]:
        return sorted(self._models)

    def model(self, model: str) -> Model:
        if model not in self._models:
            raise KeyError(f"{model} is not a data model of CIM {self.version}")
        return self._models[model]

    def roots(self, model: str) -> list[str]:
        return sorted(n for n, d in self.model(model).datasets.items() if d.parent is None)

    def root(self, model: str, dataset: str | None = None) -> str:
        """The root dataset of `dataset`, or the model's main root (named like it, else first)."""
        m = self.model(model)
        if dataset is not None:
            ds = m.datasets[dataset]
            while ds.parent is not None:
                ds = m.datasets[ds.parent]
            return ds.name
        roots = self.roots(model)
        return model if model in roots else roots[0]

    def dataset(self, model: str, dataset: str | None = None) -> Dataset:
        return self.model(model).datasets[dataset or self.root(model)]

    def tags(self, model: str, dataset: str | None = None) -> list[str]:
        return list(self.dataset(model, dataset).tags)

    def allowed_tags(self) -> set[str]:
        """Every tag any dataset's constraint names: the tags a generated add-on may set."""
        return {t for m in self._models.values() for d in m.datasets.values() for t in d.tags}

    def children(self, model: str) -> list[tuple[str, str, str]]:
        """(dataset, field, value) for datasets below the root chosen only by field="value",
        with every dataset in between chosen only by field=* (never by another tag)."""
        m = self.model(model)
        root = self.root(model)
        out = []
        for name, ds in m.datasets.items():
            match = CHILD.fullmatch(ds.constraint)
            if name == root or not match or match.group(1) == "tag":
                continue
            parent, ok = ds.parent, True
            while parent and parent != root:
                ok = ok and bool(ANY.fullmatch(m.datasets[parent].constraint))
                parent = m.datasets[parent].parent
            if ok and parent == root:
                out.append((name, match.group(1), match.group(2)))
        return sorted(out)

    def root_fields(self, model: str, dataset: str | None = None) -> dict[str, Field]:
        return self.dataset(model, self.root(model, dataset)).fields

    def required(self, model: str, dataset: str | None = None) -> list[str]:
        return sorted(f for f, d in self.root_fields(model, dataset).items() if d.recommended)

    def expected_values(self, model: str, dataset: str | None = None) -> dict[str, list[str]]:
        # "0-254"-style ranges are documentation, not a value list.
        return {
            f: d.expected_values
            for f, d in self.root_fields(model, dataset).items()
            if d.expected_values and not any("-" in v and v[0].isdigit() for v in d.expected_values)
        }

    def known_fields(self, model: str, dataset: str | None = None) -> set[str]:
        return set(self.dataset(model, dataset).fields)

    def definition_hash(self, model: str) -> str:
        return self.model(model).sha256

    def summary(self, model: str, dataset: str | None = None) -> str:
        """Compact text for the CIM mapper's prompt."""
        root = self.root(model, dataset)
        fields = self.root_fields(model, dataset)
        vals = self.expected_values(model, dataset)
        lines = [
            f"{model} (root dataset {root}, tags {', '.join(self.tags(model, root))}, "
            f"CIM {self.version}):"
        ]
        for f in sorted(fields):
            rec = " (required)" if fields[f].recommended else ""
            allowed = f" allowed: {', '.join(vals[f])}" if f in vals and len(vals[f]) <= 12 else ""
            lines.append(f"  {f}{rec}{allowed}")
        for ds, f, v in self.children(model):
            lines.append(f"  child dataset {ds}: {f}={v}")
        return "\n".join(lines)


def constraint_terms(constraint: str) -> list[str]:
    """The positive field terms of a constraint an event must satisfy (tags and macros aside)."""
    text = NOT_GROUP.sub(" ", constraint)
    if " OR " in text:
        return []  # either side may hold; never require one
    return [t for t in PLAIN_TERM.findall(text) if not t.lower().startswith("tag")]


def constraint_alternatives(constraint: str) -> list[list[str]] | None:
    """For a flat `a OR b` constraint the field terms of each side (an event meets one side),
    else None (no OR, or grouping the check does not try to read)."""
    text = INDEX_MACRO.sub(" ", NOT_GROUP.sub(" ", constraint))
    if " OR " not in text or "(" in text or ")" in text:
        return None
    return [
        [t for t in PLAIN_TERM.findall(side) if not t.lower().startswith("tag")]
        for side in text.split(" OR ")
    ]


def unproducible(constraint: str) -> list[str]:
    """Parts of a constraint an add-on cannot make true with eventtypes, tags and fields:
    macros other than the CIM index macro, subsearches, pipes, `tag::field` terms, bare words."""
    text = INDEX_MACRO.sub(" ", NOT_GROUP.sub(" ", constraint))
    text = PLAIN_TERM.sub(" ", TAG_TERM.sub(" ", text))
    return [t for t in re.split(r"[\s()]+", text) if t and t not in ("OR", "AND")]


def _from_bundled(name: str, datasets: dict) -> Model:
    objects = []
    for ds, d in datasets.items():
        fields = {
            f: Field(recommended=bool(v["recommended"]), expected_values=list(v["expected_values"]))
            for f, v in d["fields"].items()
        }
        objects.append((ds, d["parent"], list(d["constraints"]), fields))
    return _build(name, objects)


@cache
def bundled() -> Catalog:
    """The test fixture cim_spec.json as a Catalog (tests, and the v1 fallback)."""
    raw = json.loads(SPEC.read_text(encoding="utf-8"))
    models = {name: _from_bundled(name, ds) for name, ds in raw["models"].items()}
    return Catalog(models, raw["cim_version"], "bundled")
