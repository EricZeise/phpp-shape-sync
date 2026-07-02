"""Local cache of the last-seen upstream shape JSON, one snapshot per version.

Lets `check` report what changed since the last time this tool looked,
instead of just "here is the current state."
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "cache"


def _cache_path(version: str) -> Path:
    return CACHE_DIR / f"{version}.json"


def load_cached(version: str) -> dict[str, Any] | None:
    """Return the last-cached shape JSON for *version*, or None if never cached."""
    path = _cache_path(version)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save_cache(version: str, data: dict[str, Any]) -> None:
    """Persist *data* as the new cached snapshot for *version*."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(version)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
