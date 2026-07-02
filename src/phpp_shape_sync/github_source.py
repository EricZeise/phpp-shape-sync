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


def list_versions(*, with_timestamps: bool = False) -> list[dict[str, Any]]:
    """Return the shape-file JSON entries in PH-Tools/PHX's phpp_localization dir.

    Each entry: {"version": "EN_10_6IP", "name": "EN_10_6IP.json",
    "size": int, "sha": str, "download_url": str}. With *with_timestamps*,
    each entry also gets "last_commit_sha"/"last_commit_date" (None if the
    lookup fails) -- costs one extra API call per version, so it's opt-in.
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

    if with_timestamps:
        for entry in entries:
            commit = get_file_last_commit(entry["version"])
            entry["last_commit_sha"] = commit["sha"] if commit else None
            entry["last_commit_date"] = commit["date"] if commit else None

    return entries


def get_file_last_commit(version: str) -> dict[str, str] | None:
    """Return {"sha", "date"} for the most recent commit touching
    `<version>.json` upstream, or None if the lookup fails for any reason.

    Best-effort by design: a shape file's *content* can be edited (bug
    fixes) without its version stem changing, so this is how a version
    like `EN_10_6IP` gets a genuine "last touched" date distinct from just
    "when this tool last fetched it" -- but it must never block
    `generate`/`list-versions` if the extra API call fails or is rate-limited.
    """
    url = f"{API_BASE}/repos/{REPO}/commits"
    params = {"path": f"{SHAPE_DIR}/{version}.json", "per_page": 1}
    try:
        resp = requests.get(url, headers=_headers(), params=params, timeout=_TIMEOUT)
        resp.raise_for_status()
        commits = resp.json()
        if not commits:
            return None
        commit = commits[0]
        return {"sha": commit["sha"], "date": commit["commit"]["committer"]["date"]}
    except (requests.RequestException, KeyError, IndexError, ValueError):
        return None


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
