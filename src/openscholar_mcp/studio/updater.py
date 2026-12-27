"""Check remote GitHub repository tags for newer OpenScholar releases."""

from __future__ import annotations

import re
from typing import Any

import httpx

from openscholar_mcp import __version__

DEFAULT_REPO_SLUG = "miraclewt/openscholar"
_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")


def parse_semver(tag: str) -> tuple[int, int, int] | None:
    """Parse a version/tag string like 'v0.2.1' or '0.1.0' into a 3-tuple."""
    m = _SEMVER_RE.match((tag or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


async def check_for_updates(
    current_version: str = __version__,
    repo_slug: str = DEFAULT_REPO_SLUG,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Query GitHub tags API and compare the latest semver tag against current_version."""
    cur_tuple = parse_semver(current_version) or (0, 0, 0)
    tags_url = f"https://api.github.com/repos/{repo_slug}/tags"
    release_page = f"https://github.com/{repo_slug}/releases"

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(6.0, connect=4.0),
        headers={"Accept": "application/vnd.github+json"},
    )
    try:
        resp = await client.get(tags_url)
        if resp.status_code == 404:
            return {
                "current_version": current_version,
                "latest_tag": None,
                "latest_version": None,
                "has_update": False,
                "release_url": release_page,
            }
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            items = []

        best_tuple: tuple[int, int, int] | None = None
        best_tag: str | None = None
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            parsed = parse_semver(name)
            if parsed is None:
                continue
            if best_tuple is None or parsed > best_tuple:
                best_tuple = parsed
                best_tag = name

        has_update = best_tuple is not None and best_tuple > cur_tuple
        latest_ver = (
            f"{best_tuple[0]}.{best_tuple[1]}.{best_tuple[2]}"
            if best_tuple is not None
            else None
        )
        return {
            "current_version": current_version,
            "latest_tag": best_tag,
            "latest_version": latest_ver,
            "has_update": has_update,
            "release_url": release_page,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "current_version": current_version,
            "latest_tag": None,
            "latest_version": None,
            "has_update": False,
            "release_url": release_page,
            "error": str(exc),
        }
    finally:
        if owns_client:
            await client.aclose()
