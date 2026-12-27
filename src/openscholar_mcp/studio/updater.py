"""Check remote GitHub releases/tags and auto-download latest Windows installer."""

from __future__ import annotations

import re
from pathlib import Path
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


def _pick_exe_asset(assets: list[Any]) -> tuple[str | None, str | None, int | None]:
    """Select the best Windows .exe asset (preferring Setup installer over portable exe)."""
    exe_assets: list[dict[str, Any]] = []
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        if name.lower().endswith(".exe") and url:
            exe_assets.append(item)

    if not exe_assets:
        return None, None, None

    setup_first = sorted(
        exe_assets,
        key=lambda a: (0 if "setup" in str(a.get("name") or "").lower() else 1),
    )
    chosen = setup_first[0]
    size_val = chosen.get("size")
    return (
        str(chosen.get("browser_download_url")),
        str(chosen.get("name")),
        int(size_val) if isinstance(size_val, int) else None,
    )


async def check_for_updates(
    current_version: str = __version__,
    repo_slug: str = DEFAULT_REPO_SLUG,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Query GitHub latest release (with tags fallback) and compare against current_version."""
    cur_tuple = parse_semver(current_version) or (0, 0, 0)
    latest_release_url = f"https://api.github.com/repos/{repo_slug}/releases/latest"
    tags_url = f"https://api.github.com/repos/{repo_slug}/tags"
    release_page = f"https://github.com/{repo_slug}/releases"

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(8.0, connect=5.0),
        follow_redirects=True,
        headers={"Accept": "application/vnd.github+json"},
    )
    try:
        resp = await client.get(latest_release_url)
        if resp.status_code == 200:
            rel = resp.json()
            if isinstance(rel, dict):
                tag_name = str(rel.get("tag_name") or "").strip()
                parsed = parse_semver(tag_name)
                dl_url, asset_name, asset_size = _pick_exe_asset(rel.get("assets") or [])
                has_update = parsed is not None and parsed > cur_tuple
                latest_ver = (
                    f"{parsed[0]}.{parsed[1]}.{parsed[2]}" if parsed is not None else None
                )
                return {
                    "current_version": current_version,
                    "latest_tag": tag_name or None,
                    "latest_version": latest_ver,
                    "has_update": has_update,
                    "release_url": str(rel.get("html_url") or release_page),
                    "download_url": dl_url,
                    "asset_name": asset_name,
                    "asset_size": asset_size,
                }

        # Fallback to /tags (e.g. if tags exist without a formal Release)
        t_resp = await client.get(tags_url)
        if t_resp.status_code == 404:
            return {
                "current_version": current_version,
                "latest_tag": None,
                "latest_version": None,
                "has_update": False,
                "release_url": release_page,
                "download_url": None,
                "asset_name": None,
                "asset_size": None,
            }
        t_resp.raise_for_status()
        items = t_resp.json()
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
            "download_url": None,
            "asset_name": None,
            "asset_size": None,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "current_version": current_version,
            "latest_tag": None,
            "latest_version": None,
            "has_update": False,
            "release_url": release_page,
            "download_url": None,
            "asset_name": None,
            "asset_size": None,
            "error": str(exc),
        }
    finally:
        if owns_client:
            await client.aclose()


def default_update_download_dir() -> Path:
    downloads = Path.home() / "Downloads"
    if downloads.is_dir():
        return downloads.resolve()
    return (Path.home() / "Documents" / "OpenScholarStudio" / "updates").resolve()


async def download_latest_installer(
    download_url: str,
    filename: str | None = None,
    dest_dir: Path | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Download the latest GitHub Release .exe asset to local disk."""
    url = (download_url or "").strip()
    if not url.startswith(("https://github.com/", "https://objects.githubusercontent.com/")):
        raise ValueError("仅支持从 GitHub 官方 Release 地址下载更新包。")

    safe_name = Path(filename or url.rsplit("/", 1)[-1] or "OpenScholarStudio-Setup.exe").name
    if not safe_name.lower().endswith(".exe"):
        safe_name += ".exe"

    target_dir = (dest_dir or default_update_download_dir()).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = (target_dir / safe_name).resolve()

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(180.0, connect=15.0),
        follow_redirects=True,
    )
    try:
        async with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with dest.open("wb") as fh:
                async for chunk in resp.aiter_bytes(chunk_size=65536):
                    if chunk:
                        fh.write(chunk)
        size_bytes = dest.stat().st_size
        if size_bytes < 1024:
            raise RuntimeError("下载的安装包异常偏小，请前往 GitHub Releases 手动下载。")
        return {
            "saved_path": str(dest),
            "filename": dest.name,
            "size_bytes": size_bytes,
        }
    finally:
        if owns_client:
            await client.aclose()
