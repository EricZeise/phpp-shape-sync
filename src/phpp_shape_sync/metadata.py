"""Provenance metadata embedded in generated field-map files.

`generate`/`normalize` output carries a `key: value` block inside a single
HTML comment, in the file's preamble (before the first `## ` heading) --
the same region `normalize`'s own `<!-- normalized: ... -->` annotations
already live in safely. `map_parser.py` never parses anything there except
by scanning for `##`/`###` headings, tables, and bullets, none of which a
comment matches, so this is invisible to PHX_pyxl/PHX_xlwg and to any
hand-written file that predates this feature (`extract_metadata` on such a
file just returns `{}`, never an error).

This lets two `output/*.md` files be compared without re-fetching upstream:
which shape-file commit each came from, when `generate`/`normalize` ran,
and (for a normalized file) which representative workbook was used.
"""

from __future__ import annotations

import re

_BLOCK_RE = re.compile(r"<!-- phpp-shape-sync metadata\n(.*?)\n-->\n?", re.DOTALL)
_START = "<!-- phpp-shape-sync metadata"
_END = "-->"


def extract_metadata(text: str) -> dict[str, str]:
    """Parse the phpp-shape-sync metadata block, or {} if none is present."""
    m = _BLOCK_RE.search(text)
    if not m:
        return {}
    fields: dict[str, str] = {}
    for raw_line in m.group(1).splitlines():
        line = raw_line.strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def render_metadata_block(fields: dict[str, str]) -> str:
    """Render *fields* as a phpp-shape-sync metadata HTML comment block."""
    lines = [_START]
    for key, value in fields.items():
        lines.append(f"     {key}: {value}")
    lines.append(_END)
    return "\n".join(lines)


def upsert_metadata_block(text: str, updates: dict[str, str]) -> str:
    """Merge *updates* into *text*'s existing metadata block (if any).

    Field order is preserved for keys already present; new keys from
    *updates* are appended. Inserts a fresh block right after the `# `
    title line if *text* has none yet.
    """
    existing = extract_metadata(text)
    merged = {**existing, **updates}
    block = render_metadata_block(merged)

    if _START in text:
        return _BLOCK_RE.sub(block + "\n", text, count=1)

    lines = text.splitlines()
    if lines and lines[0].startswith("# "):
        lines[1:1] = ["", block]
    else:
        lines[0:0] = [block, ""]
    result = "\n".join(lines)
    if not result.endswith("\n"):
        result += "\n"
    return result
