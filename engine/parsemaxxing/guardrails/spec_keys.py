"""The spec key table: which .conf keys exist in a Splunk version (design 7.12 "Spec bundles").

A spec bundle is the archive an admin makes on any node (`system/README`, `system/default/
props.conf`, `splunk.version`), or the one collected from the sandbox. Code parses the spec
format (no AI): `[stanza]` headers, `key = <type>` lines, `*` description lines, `Default:`
lines and deprecation notes. A class key such as `EXTRACT-<class>` becomes a prefix pattern.

The gate then blocks a key the target version does not have and warns on a deprecated one.
With no bundle for the version it warns that the check was skipped; it never silently passes.
Splunk's spec files are never committed; tests write their own spec-format files.
"""

import hashlib
import re
from dataclasses import dataclass

from parsemaxxing.environments.versions import unsupported
from parsemaxxing.tools.safe_tar import ArchiveRefused, read_members

MAX_SPEC_BYTES = 4 * 1024 * 1024
MAX_KEYS = 50_000
SPEC_FILE = re.compile(r"system/README/([a-z0-9_]{1,64})\.conf\.spec")
DEFAULT_PROPS = "system/default/props.conf"
VERSION_FILE = "splunk.version"
KEY_LINE = re.compile(r"([A-Za-z_<][A-Za-z0-9_.:<>|\-]{0,199})\s*=\s*(.*)")
PLACEHOLDER = re.compile(r"<[^<>]{1,100}>")
DEFAULT = re.compile(r"\*\s*Default(?:s to|:)\s*(.*)", re.IGNORECASE)
DEPRECATED = re.compile(r"\bdeprecated\b", re.IGNORECASE)
# Files whose keys are themselves free names (tags.conf: `<tag> = enabled`).
FREE_KEY_FILES = {"tags"}


class ClassKey:
    """A class key's instances: each placeholder stands for one or more characters. Matched
    by finding the literal parts left to right (no regex, so no backtracking on hostile specs:
    the leftmost fit is always the best one for one-or-more wildcards)."""

    def __init__(self, parts: list[str]):
        self.parts = parts

    def fullmatch(self, key: str) -> bool:
        first, *mid, last = self.parts
        if not key.startswith(first) or not key.endswith(last):
            return False
        pos, end = len(first), len(key) - len(last)
        for lit in mid:
            i = key.find(lit, pos + 1, end - 1)
            if i < 0:
                return False
            pos = i + len(lit)
        return end - pos >= 1


class SpecRefused(ValueError):
    """A spec file or bundle the parser refuses; the message says why."""


@dataclass
class SpecKey:
    file: str
    stanza: str
    key: str
    type: str = ""
    default_value: str | None = None
    description: str = ""
    deprecated: bool = False
    version: str = ""

    @property
    def pattern(self) -> ClassKey | None:
        """For a class key (`EXTRACT-<class>`) the matcher its instances fit, else None."""
        if not PLACEHOLDER.search(self.key):
            return None
        return ClassKey(PLACEHOLDER.split(self.key))


@dataclass
class SpecBundle:
    version: str
    keys: list[SpecKey]
    sha256: str = ""


def parse_spec(text: str, file: str, version: str) -> list[SpecKey]:
    """Every setting of one .conf.spec file. `file` is the conf name, e.g. "props"."""
    if len(text) > MAX_SPEC_BYTES or len(text.encode("utf-8")) > MAX_SPEC_BYTES:
        raise SpecRefused(f"{file}.conf.spec is larger than {MAX_SPEC_BYTES} bytes")
    keys: list[SpecKey] = []
    stanza, current = "default", None
    for line in text.splitlines():
        s = line.rstrip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("[") and s.endswith("]"):
            stanza, current = s[1:-1].strip()[:200], None
            continue
        if s.lstrip().startswith("*"):
            if current is None:
                continue
            if m := DEFAULT.match(s.lstrip()):
                current.default_value = m.group(1).strip()[:500]
            if DEPRECATED.search(s):
                current.deprecated = True
            if len(current.description) < 4000:
                current.description += s.lstrip()[1:].strip() + " "
            continue
        m = KEY_LINE.fullmatch(s)
        if m and line[0] not in " \t":
            current = SpecKey(file, stanza, m.group(1), m.group(2).strip()[:500], version=version)
            keys.append(current)
            if len(keys) > MAX_KEYS:
                raise SpecRefused(f"{file}.conf.spec has more than {MAX_KEYS} keys")
        else:
            current = None  # free text between settings ends the description
    for k in keys:
        k.description = k.description.strip()
    return keys


class KeyTable:
    def __init__(self, version: str, keys: list[SpecKey]):
        self.version = version
        self._exact: dict[tuple[str, str], list[SpecKey]] = {}
        self._patterns: list[tuple[str, ClassKey, SpecKey]] = []
        for k in keys:
            pattern = k.pattern
            if pattern is None:
                self._exact.setdefault((k.file, k.key), []).append(k)
            elif not k.key.startswith("<") or k.file in FREE_KEY_FILES:
                # A key that is only a placeholder would match anything: only free-key files.
                self._patterns.append((k.file, pattern, k))

    def lookup(self, file: str, key: str) -> SpecKey | None:
        """The spec record for a key (exact first, then class patterns); a key documented in
        several stanzas counts as deprecated only if every record says so."""
        found = self._exact.get((file, key))
        if found:
            return next((k for k in found if not k.deprecated), found[0])
        matches = [k for f, p, k in self._patterns if f == file and p.fullmatch(key)]
        if not matches:
            return None
        return next((k for k in matches if not k.deprecated), matches[0])


def check_keys(
    confs: dict[str, dict[str, dict[str, str]]], table: KeyTable | None, version: str = ""
) -> tuple[list[str], list[str]]:
    """(blocked, warnings) for every key the add-on writes, against the target version."""
    if table is None:
        return [], [f"key check skipped: no spec bundle for Splunk {version or 'unknown'}"]
    blocked, warnings = [], []
    for conf, stanzas in confs.items():
        for stanza, settings in stanzas.items():
            for key in settings:
                spec = table.lookup(conf, key)
                if spec is None:
                    blocked.append(
                        f"{conf}.conf [{stanza}] {key} does not exist in Splunk {table.version}"
                    )
                elif spec.deprecated:
                    warnings.append(
                        f"{conf}.conf [{stanza}] {key} is deprecated in Splunk {table.version}"
                    )
    return blocked, warnings


def _defaults(text: str) -> dict[str, str]:
    """The [default] stanza of system/default/props.conf."""
    out, stanza = {}, None
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("[") and s.endswith("]"):
            stanza = s[1:-1]
        elif stanza == "default" and "=" in s:
            k, _, v = s.partition("=")
            out[k.strip()] = v.strip()[:500]
    return out


def read_bundle(data: bytes) -> SpecBundle:
    """Parse an uploaded or collected spec bundle (tar.gz) in memory."""
    try:
        members = read_members(
            data,
            lambda n: bool(SPEC_FILE.fullmatch(n)) or n in (DEFAULT_PROPS, VERSION_FILE),
        )
    except ArchiveRefused as e:
        raise SpecRefused(str(e)) from None
    if VERSION_FILE not in members:
        raise SpecRefused("the bundle has no splunk.version")
    try:
        text = {n: b.decode("utf-8") for n, b in members.items()}
    except UnicodeDecodeError:
        raise SpecRefused("a spec file is not UTF-8") from None
    version = next(
        (
            ln.partition("=")[2].strip()
            for ln in text[VERSION_FILE].splitlines()
            if ln.strip().startswith("VERSION=")
        ),
        "",
    )
    if not re.fullmatch(r"\d{1,3}(?:\.\d{1,4}){1,3}", version):
        raise SpecRefused("splunk.version has no readable VERSION")
    if problem := unsupported(version):
        raise SpecRefused(problem)
    keys: list[SpecKey] = []
    for name in sorted(text):
        if m := SPEC_FILE.fullmatch(name):
            keys += parse_spec(text[name], m.group(1), version)
            if len(keys) > MAX_KEYS:
                raise SpecRefused(f"the bundle has more than {MAX_KEYS} keys")
    if not keys:
        raise SpecRefused("the bundle has no .conf.spec files")
    defaults = _defaults(text.get(DEFAULT_PROPS, ""))
    for k in keys:
        if k.file == "props" and k.default_value is None and k.key in defaults:
            k.default_value = defaults[k.key]
    return SpecBundle(version, keys, hashlib.sha256(data).hexdigest())
