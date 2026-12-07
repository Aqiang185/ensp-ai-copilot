from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

# Guard stdout/stderr in PyInstaller --noconsole mode so logging never crashes
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from app.config import DATA_DIR  # noqa: E402
from app.main import app  # noqa: E402


def pick_port(preferred: int = 8000) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_for_server(url: str, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def find_chromium_app_browser() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        shutil.which("msedge") or "",
        shutil.which("chrome") or "",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="eNSP AI Copilot Desktop & MCP Launcher")
    parser.add_argument("--port", type=int, default=8000, help="Preferred localhost port")
    parser.add_argument("--browser", action="store_true", help="Open in default browser instead of app window")
    parser.add_argument("--no-open", action="store_true", help="Start server only without opening UI")
    parser.add_argument("--mcp", action="store_true", help="Run as a stdio JSON-RPC 2.0 MCP Server")
    args = parser.parse_args()

    if args.mcp:
        from app.mcp_server import run_mcp_stdio

        run_mcp_stdio()
        return

    port = pick_port(args.port)
    url = f"http://127.0.0.1:{port}"

    config = uvicorn.Config(
        app=app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        log_config=None,
    )
    server = uvicorn.Server(config)

    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    if not wait_for_server(f"{url}/api/health", timeout=15.0):
        sys.exit(1)

    if args.no_open:
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
        return

    browser_exe = None if args.browser else find_chromium_app_browser()
    if browser_exe:
        # Clean up stale per-instance profiles left by previous runs
        for stale in DATA_DIR.glob(".app_profile_*"):
            if stale.is_dir():
                shutil.rmtree(stale, ignore_errors=True)

        # Use a unique per-launch profile dir so Edge never delegates to an existing
        # window and exits immediately (which would prematurely stop our server).
        profile_dir = DATA_DIR / f".app_profile_{os.getpid()}"
        profile_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            browser_exe,
            f"--app={url}",
            f"--user-data-dir={profile_dir}",
            "--window-size=1440,860",
            "--new-window",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-mode",
        ]
        t_launch = time.monotonic()
        proc = subprocess.Popen(cmd)
        try:
            proc.wait()
            # Safety net: if browser delegated immediately (<2.5s), keep server alive
            if time.monotonic() - t_launch < 2.5:
                while server_thread.is_alive():
                    time.sleep(0.5)
        except KeyboardInterrupt:
            proc.terminate()
        finally:
            server.should_exit = True
            server_thread.join(timeout=3.0)
            shutil.rmtree(profile_dir, ignore_errors=True)
    else:
        webbrowser.open(url)
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True


if __name__ == "__main__":
    main()
