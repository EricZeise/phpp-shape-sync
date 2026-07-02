"""Structural diff between two PHPP shape JSON dicts.

Flattens both to leaf paths (worksheet.section.field...) and reports
what was added, removed, or changed -- a human-readable early warning
before anything gets rendered to markdown.
"""

from __future__ import annotations

from typing import Any


def _flatten(data: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten a nested dict into {"a.b.c": leaf_value, ...}.

    Leaf values are anything that isn't itself a dict (str, int, float,
    None, or a dict of options -- treated as a leaf so option-set changes
    show up as one changed line rather than a wall of per-code noise).
    """
    flat: dict[str, Any] = {}
    if isinstance(data, dict) and prefix.split(".")[-1:] != ["options"]:
        for key, value in data.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            flat.update(_flatten(value, path))
    else:
        flat[prefix] = data
    return flat


def diff_shapes(old: dict[str, Any] | None, new: dict[str, Any]) -> list[str]:
    """Return a list of human-readable diff lines between *old* and *new*.

    If *old* is None (no prior cache), every leaf in *new* is reported added.
    """
    old_flat = _flatten(old) if old is not None else {}
    new_flat = _flatten(new)

    old_keys = set(old_flat)
    new_keys = set(new_flat)

    lines: list[str] = []
    for key in sorted(new_keys - old_keys):
        lines.append(f"+ {key} = {new_flat[key]!r}")
    for key in sorted(old_keys - new_keys):
        lines.append(f"- {key} (was {old_flat[key]!r})")
    for key in sorted(old_keys & new_keys):
        if old_flat[key] != new_flat[key]:
            lines.append(f"~ {key}: {old_flat[key]!r} -> {new_flat[key]!r}")
    return lines
