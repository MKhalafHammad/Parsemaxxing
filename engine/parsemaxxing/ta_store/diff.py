"""Compare two versions' files (design 7.15 "Compare any two versions").

Structured rows for the UI, never unified-diff text. Works in either order. `.conf` files are
parsed by the same parser promotion and the gate use (`promote.parse_conf`). Binary or non-UTF-8
files are reported as changed without text rows.
"""

import difflib

from parsemaxxing.orchestrator.promote import parse_conf

MAX_LINES = 20_000  # per file side; past it the file gets no text rows
MAX_ROWS = 50_000  # text rows over the whole comparison


def _text(raw: bytes | None) -> str | None:
    if raw is None:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _conf_rows(a: str, b: str) -> list[dict]:
    old, new = parse_conf(a), parse_conf(b)
    rows = []
    for stanza in sorted(old.keys() | new.keys()):
        if stanza not in new or stanza not in old:
            status = "removed" if stanza not in new else "added"
            if not (old.get(stanza) or new.get(stanza)):  # an empty stanza still shows
                rows.append(
                    {"stanza": stanza, "key": None, "status": status, "from": None, "to": None}
                )
        ks, kn = old.get(stanza, {}), new.get(stanza, {})
        for key in sorted(ks.keys() | kn.keys()):
            f, t = ks.get(key), kn.get(key)
            if f != t:
                status = "added" if f is None else "removed" if t is None else "changed"
                rows.append({"stanza": stanza, "key": key, "status": status, "from": f, "to": t})
    return rows


def _text_rows(x: list[str], y: list[str]) -> list[dict]:
    rows: list[dict] = []

    def row(op: str, i: int | None, j: int | None) -> None:
        rows.append(
            {
                "op": op,
                "from_no": None if i is None else i + 1,
                "to_no": None if j is None else j + 1,
                "from": None if i is None else x[i],
                "to": None if j is None else y[j],
            }
        )

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                row("same", i1 + k, j1 + k)
            continue
        pairs = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        for k in range(pairs):
            row("change", i1 + k, j1 + k)
        for i in range(i1 + pairs, i2):
            row("remove", i, None)
        for j in range(j1 + pairs, j2):
            row("add", None, j)
    return rows


def compare(from_files: dict[str, bytes], to_files: dict[str, bytes]) -> dict:
    """{files: [{path, status, truncated?}], confs: {path: [{stanza, key, status, from, to}]},
    text: {path: [{op, from_no, to_no, from, to}]}, truncated: bool}; confs list only
    added/removed/changed keys, text is given for every file that is not the same and is UTF-8 on
    both sides, unless it passes MAX_LINES or the comparison passes MAX_ROWS: then that file is
    marked truncated with no text rows and the top-level truncated flag is set."""
    files, confs, text, rows_left, truncated = [], {}, {}, MAX_ROWS, False
    for path in sorted(from_files.keys() | to_files.keys()):
        a, b = from_files.get(path), to_files.get(path)
        status = (
            "added" if a is None else "removed" if b is None else "same" if a == b else "changed"
        )
        files.append({"path": path, "status": status})
        if status == "same":
            continue
        ta, tb = _text(a), _text(b)
        if ta is None or tb is None:
            continue
        if path.endswith(".conf"):
            confs[path] = _conf_rows(ta, tb)
        x, y = ta.splitlines(), tb.splitlines()
        rows = _text_rows(x, y) if max(len(x), len(y)) <= MAX_LINES else None
        if rows is None or len(rows) > rows_left:
            files[-1]["truncated"] = truncated = True
            continue
        rows_left -= len(rows)
        text[path] = rows
    return {"files": files, "confs": confs, "text": text, "truncated": truncated}
