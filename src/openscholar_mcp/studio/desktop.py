"""Desktop GUI launcher for OpenScholar Studio (pywebview + embedded Uvicorn)."""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import uvicorn

from openscholar_mcp.studio.app import app
from openscholar_mcp.studio.updater import (
    launch_installer_detached,
    load_pending_update,
    mark_pending_update_attempted,
)


def _ensure_std_streams() -> None:
    """Provide non-None stdout/stderr when frozen with PyInstaller console=False."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def _find_free_port(host: str = "127.0.0.1", preferred: int = 8765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, preferred))
            return preferred
        except OSError:
            sock.bind((host, 0))
            return int(sock.getsockname()[1])


def _wait_for_server(url: str, timeout: float = 12.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{url}/api/health", timeout=1.0)
            if resp.status_code == 200:
                return
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.15)


def launch_desktop() -> None:
    """Start the ASGI backend in a background thread and open the desktop window."""
    _ensure_std_streams()
    os.environ["OPENSCHOLAR_DESKTOP"] = "1"

    pending = load_pending_update()
    if (
        getattr(sys, "frozen", False)
        and pending
        and pending.get("auto_install_on_restart")
        and not pending.get("attempted")
    ):
        try:
            mark_pending_update_attempted()
            launch_installer_detached(
                Path(pending["saved_path"]),
                current_pid=os.getpid(),
                current_exe=sys.executable,
            )
            return
        except Exception:  # noqa: BLE001
            pass

    host = "127.0.0.1"
    port = _find_free_port(host=host, preferred=8765)
    url = f"http://{host}:{port}"

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        log_config=None,
        use_colors=False,
    )
    server = uvicorn.Server(config)

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_for_server(url)

    try:
        import webview

        storage_dir = (Path.home() / "Documents" / "OpenScholarStudio" / "webview_data").resolve()
        storage_dir.mkdir(parents=True, exist_ok=True)
        webview.create_window(
            "OpenScholar Studio",
            url,
            width=1360,
            height=860,
            min_size=(1024, 680),
        )
        webview.start(private_mode=False, storage_path=str(storage_dir))
    except Exception:  # noqa: BLE001
        webbrowser.open(url)
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    finally:
        server.should_exit = True
        os._exit(0)


if __name__ == "__main__":
    launch_desktop()
