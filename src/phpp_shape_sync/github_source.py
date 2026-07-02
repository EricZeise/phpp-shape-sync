"""Lists and fetches PHPP shape-file JSON from PH-Tools/PHX on GitHub.

Upstream location: PH-Tools/PHX, PHX/PHPP/phpp_localization/*.json --
each file is one PHPP localization/version (e.g. EN_10_6IP.json), loaded
by PHX itself via PhppShape.model_validate_json() (see that repo's
phpp_localization/load.py). This module only reads from the public repo;
it never writes anything upstream.
"""

from __future__ import annotations

import os
from typing import Any

import requests

REPO = "PH-Tools/PHX"
SHAPE_DIR = "PHX/PHPP/phpp_localization"
API_BASE = "https://api.github.com"
_NON_SHAPE_FILES = {"__init__.py", "load.py", "shape_model.py"}
_TIMEOUT = 30


class GitHubSourceError(Exception):
    """Raised when the upstream PHX repo can't be listed or fetched."""


def _headers() -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def list_versions() -> list[dict[str, Any]]:
    """Return the shape-file JSON entries in PH-Tools/PHX's phpp_localization dir.

    Each entry: {"version": "EN_10_6IP", "name": "EN_10_6IP.json",
    "size": int, "sha": str, "download_url": str}.
    """
    url = f"{API_BASE}/repos/{REPO}/contents/{SHAPE_DIR}"
    try:
        resp = requests.get(url, headers=_headers(), timeout=_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise GitHubSourceError(f"Failed to list {REPO}:{SHAPE_DIR}: {exc}") from exc

    entries = []
    for item in resp.json():
        name = item.get("name", "")
        if not name.endswith(".json") or name in _NON_SHAPE_FILES:
            continue
        entries.append(
            {
                "version": name.removesuffix(".json"),
                "name": name,
                "size": item.get("size"),
                "sha": item.get("sha"),
                "download_url": item.get("download_url"),
            }
        )
    entries.sort(key=lambda e: e["version"])
    return entries


def fetch_shape_json(version: str) -> dict[str, Any]:
    """Download and parse `<version>.json` from PH-Tools/PHX. Raises GitHubSourceError."""
    url = f"https://raw.githubusercontent.com/{REPO}/main/{SHAPE_DIR}/{version}.json"
    try:
        resp = requests.get(url, headers=_headers(), timeout=_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise GitHubSourceError(f"Failed to fetch shape file {version!r}: {exc}") from exc

    try:
        return resp.json()
    except ValueError as exc:
        raise GitHubSourceError(
            f"Shape file {version!r} did not return valid JSON (got {len(resp.text)} bytes)"
        ) from exc
