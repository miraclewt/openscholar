"""Check remote GitHub releases/tags and auto-download latest Windows installer."""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from openscholar_mcp import __version__
from openscholar_mcp.config import get_settings

DEFAULT_REPO_SLUG = "miraclewt/openscholar"
APP_UNINSTALL_ID = "{7A9B4C2D-6E1F-4F2A-8B3D-9E5C1A2B3C4D}"
_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
_VERSION_IN_NAME_RE = re.compile(r"(\d+\.\d+\.\d+)")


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
        timeout=httpx.Timeout(10.0, connect=6.0),
        follow_redirects=True,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"OpenScholarStudio/{current_version}",
        },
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

        # Fallback: follow github.com/<repo>/releases/latest redirect (avoids API 403/429 rate limits)
        try:
            web_resp = await client.get(
                f"https://github.com/{repo_slug}/releases/latest",
                follow_redirects=False,
            )
            loc = web_resp.headers.get("location") or ""
            m = re.search(r"/releases/tag/([^/?#]+)", loc)
            if m:
                tag_name = m.group(1).strip()
                parsed = parse_semver(tag_name)
                if parsed is not None:
                    latest_ver = f"{parsed[0]}.{parsed[1]}.{parsed[2]}"
                    setup_name = f"OpenScholarStudio-Setup-{latest_ver}.exe"
                    return {
                        "current_version": current_version,
                        "latest_tag": tag_name,
                        "latest_version": latest_ver,
                        "has_update": parsed > cur_tuple,
                        "release_url": f"https://github.com/{repo_slug}/releases/tag/{tag_name}",
                        "download_url": f"https://github.com/{repo_slug}/releases/download/{tag_name}/{setup_name}",
                        "asset_name": setup_name,
                        "asset_size": None,
                    }
        except Exception:  # noqa: BLE001
            pass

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


def _is_allowed_github_download_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host == "github.com" or host.endswith(".githubusercontent.com")


async def download_latest_installer(
    download_url: str,
    filename: str | None = None,
    dest_dir: Path | None = None,
    expected_size: int | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Download the latest GitHub Release .exe asset to local disk atomically."""
    url = (download_url or "").strip()
    if not _is_allowed_github_download_url(url):
        raise ValueError("仅支持从 GitHub 官方 Release 地址下载更新包。")

    safe_name = Path(filename or url.rsplit("/", 1)[-1] or "OpenScholarStudio-Setup.exe").name
    if not safe_name.lower().endswith(".exe"):
        safe_name += ".exe"

    target_dir = (dest_dir or default_update_download_dir()).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = (target_dir / safe_name).resolve()
    part_path = dest.with_suffix(".exe.part")

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(120.0, connect=15.0),
        follow_redirects=True,
        headers={"User-Agent": f"OpenScholarStudio/{__version__}"},
    )
    try:
        last_exc: Exception | None = None
        for _attempt in range(2):
            try:
                if part_path.exists():
                    part_path.unlink(missing_ok=True)
                async with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    with part_path.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            if chunk:
                                fh.write(chunk)
                size_bytes = part_path.stat().st_size
                if size_bytes < 1024:
                    raise RuntimeError("下载的安装包异常偏小，请前往 GitHub Releases 手动下载。")
                if expected_size and expected_size > 1024 and size_bytes != expected_size:
                    raise RuntimeError(
                        f"下载文件大小不完整（{size_bytes} / {expected_size} 字节），请重试或前往 GitHub Releases 手动下载。"
                    )
                os.replace(part_path, dest)
                return {
                    "saved_path": str(dest),
                    "filename": dest.name,
                    "size_bytes": size_bytes,
                }
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                part_path.unlink(missing_ok=True)
        raise RuntimeError(f"下载更新失败：{last_exc}") from last_exc
    finally:
        if owns_client:
            await client.aclose()


def extract_version_from_filename(filename: str) -> str | None:
    """Extract a semver string like '0.1.8' from an installer filename."""
    m = _VERSION_IN_NAME_RE.search(filename or "")
    return m.group(1) if m else None


def pending_update_path(cache_dir: Path | None = None) -> Path:
    base = (cache_dir or get_settings().cache_dir).resolve()
    return base / "pending_update.json"


def save_pending_update(
    saved_path: str,
    version: str | None = None,
    filename: str | None = None,
    size_bytes: int | None = None,
    auto_install_on_restart: bool = True,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Persist a downloaded installer record so restart can automatically install it."""
    target = Path(saved_path).resolve()
    resolved_ver = (version or extract_version_from_filename(target.name) or "").strip() or None
    payload: dict[str, Any] = {
        "saved_path": str(target),
        "filename": filename or target.name,
        "version": resolved_ver,
        "size_bytes": size_bytes,
        "auto_install_on_restart": bool(auto_install_on_restart),
        "attempted": False,
    }
    state_file = pending_update_path(cache_dir)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = state_file.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_file, state_file)
    return payload


def clear_pending_update(cache_dir: Path | None = None) -> None:
    with contextlib.suppress(Exception):
        pending_update_path(cache_dir).unlink(missing_ok=True)


def load_pending_update(
    cache_dir: Path | None = None,
    current_version: str = __version__,
) -> dict[str, Any] | None:
    """Load pending update metadata; clean up if missing, invalid, or already installed."""
    state_file = pending_update_path(cache_dir)
    if not state_file.is_file():
        return None
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        clear_pending_update(cache_dir)
        return None
    if not isinstance(data, dict):
        clear_pending_update(cache_dir)
        return None

    raw_path = str(data.get("saved_path") or "").strip()
    if not raw_path:
        clear_pending_update(cache_dir)
        return None
    target = Path(raw_path).resolve()
    if not target.is_file() or target.suffix.lower() != ".exe":
        clear_pending_update(cache_dir)
        return None

    ver = str(data.get("version") or extract_version_from_filename(target.name) or "").strip()
    cur_tuple = parse_semver(current_version)
    ver_tuple = parse_semver(ver) if ver else None
    if cur_tuple is not None and ver_tuple is not None and ver_tuple <= cur_tuple:
        clear_pending_update(cache_dir)
        return None

    data["saved_path"] = str(target)
    if ver and not data.get("version"):
        data["version"] = ver
    return data


def mark_pending_update_attempted(cache_dir: Path | None = None) -> None:
    """Mark pending update as attempted so a failed/cancelled install never loops on restart."""
    state_file = pending_update_path(cache_dir)
    if not state_file.is_file():
        return
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data["attempted"] = True
            data["auto_install_on_restart"] = False
            tmp_file = state_file.with_suffix(".json.tmp")
            tmp_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp_file, state_file)
    except Exception:  # noqa: BLE001
        pass


def _ps_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _clean_subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env.keys()):
        if key.startswith(("_MEI", "_PYI_")) or key in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE"):
            env.pop(key, None)
    return env


def build_windows_updater_script(
    installer_path: Path,
    current_pid: int,
    current_exe: str,
    app_id: str = APP_UNINSTALL_ID,
) -> str:
    """Build a PowerShell script that waits for app exit, silently installs, and relaunches."""
    is_setup = "setup" in installer_path.name.lower()
    return f"""$ErrorActionPreference = 'SilentlyContinue'
$installerPath = {_ps_single_quote(str(installer_path))}
$currentPid = {int(current_pid)}
$currentExe = {_ps_single_quote(str(current_exe or ""))}
$isSetup = {'$true' if is_setup else '$false'}
$appId = {_ps_single_quote(app_id)}

try {{
    for ($i = 0; $i -lt 24; $i++) {{
        $alivePid = Get-Process -Id $currentPid -ErrorAction SilentlyContinue
        $aliveApp = Get-Process -Name 'OpenScholarStudio' -ErrorAction SilentlyContinue
        if (-not $alivePid -and -not $aliveApp) {{ break }}
        Start-Sleep -Milliseconds 250
    }}
    $stillRunning = Get-Process -Name 'OpenScholarStudio' -ErrorAction SilentlyContinue
    if ($stillRunning) {{
        $stillRunning | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
    }}

    if (-not (Test-Path -LiteralPath $installerPath)) {{ exit 1 }}
    Unblock-File -LiteralPath $installerPath -ErrorAction SilentlyContinue

    if ($isSetup) {{
        $proc = Start-Process -FilePath $installerPath -ArgumentList @('/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART') -Wait -PassThru
        Start-Sleep -Milliseconds 400
        $targetExe = $null
        $regPaths = @(
            "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\${{appId}}_is1",
            "HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\${{appId}}_is1",
            "HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\${{appId}}_is1"
        )
        foreach ($rp in $regPaths) {{
            if (Test-Path $rp) {{
                $props = Get-ItemProperty -Path $rp -ErrorAction SilentlyContinue
                $loc = $props.InstallLocation
                if (-not $loc) {{ $loc = $props.'Inno Setup: App Path' }}
                if ($loc) {{
                    $cand = Join-Path $loc 'OpenScholarStudio.exe'
                    if (Test-Path -LiteralPath $cand) {{ $targetExe = $cand; break }}
                }}
            }}
        }}
        if (-not $targetExe) {{
            $fallbacks = @()
            if ($env:LOCALAPPDATA) {{ $fallbacks += (Join-Path $env:LOCALAPPDATA 'Programs\\OpenScholar Studio\\OpenScholarStudio.exe') }}
            if ($env:ProgramFiles) {{ $fallbacks += (Join-Path $env:ProgramFiles 'OpenScholar Studio\\OpenScholarStudio.exe') }}
            $pf86 = ${{env:ProgramFiles(x86)}}
            if ($pf86) {{ $fallbacks += (Join-Path $pf86 'OpenScholar Studio\\OpenScholarStudio.exe') }}
            foreach ($fb in $fallbacks) {{
                if ($fb -and (Test-Path -LiteralPath $fb)) {{ $targetExe = $fb; break }}
            }}
        }}
        if (-not $targetExe -and $currentExe -and ($currentExe -like '*OpenScholarStudio.exe') -and (Test-Path -LiteralPath $currentExe)) {{
            $targetExe = $currentExe
        }}
        if ($targetExe -and $proc -and $proc.ExitCode -eq 0) {{
            Start-Process -FilePath $targetExe -WorkingDirectory (Split-Path -Parent $targetExe)
        }}
    }} else {{
        $targetExe = $installerPath
        if ($currentExe -and ($currentExe -like '*OpenScholarStudio.exe') -and ($currentExe -ne $installerPath)) {{
            Copy-Item -LiteralPath $installerPath -Destination $currentExe -Force -ErrorAction Stop
            $targetExe = $currentExe
        }}
        if (Test-Path -LiteralPath $targetExe) {{
            Start-Process -FilePath $targetExe -WorkingDirectory (Split-Path -Parent $targetExe)
        }}
    }}
}} finally {{
    Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
}}
"""


def launch_installer_detached(
    installer_path: Path,
    current_pid: int | None = None,
    current_exe: str | None = None,
) -> None:
    """Spawn a detached helper that waits for exit, silently runs the installer, and relaunches."""
    target = Path(installer_path).resolve()
    if not target.is_file() or target.suffix.lower() != ".exe":
        raise ValueError("非法的安装包路径")

    if os.name != "nt":
        subprocess.Popen([str(target)], close_fds=True)
        return

    pid = current_pid if current_pid is not None else os.getpid()
    exe = current_exe if current_exe is not None else sys.executable
    script_text = build_windows_updater_script(target, current_pid=pid, current_exe=exe)

    fd, raw_script = tempfile.mkstemp(prefix="openscholar_update_", suffix=".ps1")
    os.close(fd)
    script_path = Path(raw_script)
    script_path.write_text(script_text, encoding="utf-8-sig")

    powershell_exe = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    ps_cmd = str(powershell_exe) if powershell_exe.is_file() else "powershell.exe"
    args = [
        ps_cmd,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
        str(script_path),
    ]

    base_flags = (
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    )
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
    env = _clean_subprocess_env()

    for flags in (base_flags | breakaway, base_flags):
        try:
            subprocess.Popen(
                args,
                cwd=str(target.parent),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=flags,
            )
            return
        except OSError:
            continue
    raise RuntimeError("无法启动独立的自动更新进程")
