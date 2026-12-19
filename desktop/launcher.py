"""
KAI Wellness Retreats — Native Windows Desktop CRM Launcher (KAI-CRM.exe).

Boots the embedded FastAPI backend + Next.js standalone CRM UI on collision-free
local loopback ports and renders the CRM inside a native Edge WebView2 window.
"""

from __future__ import annotations

import argparse
import atexit
import ctypes
import json
import logging
import os
from pathlib import Path
import sys
import traceback
import urllib.error
import urllib.request
import webbrowser

# CRITICAL: Bootstrap writable paths, .env secrets, and --noconsole safe logging
# BEFORE importing backend.* or uvicorn.
from desktop.runtime_env import bootstrap_desktop_environment

ENV_INFO = bootstrap_desktop_environment()
logger = logging.getLogger("kai_desktop.launcher")

from desktop import APP_NAME, APP_VERSION
from desktop.process_manager import DesktopStackManager
from desktop.splash import render_error_html, render_splash_html


class _SingleInstanceGuard:
    """Prevents multiple simultaneous desktop CRM instances from colliding on SQLite."""

    def __init__(self, name: str = "Local\\KAI_Sanctuary_CRM_Desktop_v2") -> None:
        self._handle = None
        self._already_running = False
        if os.name == "nt":
            try:
                kernel32 = ctypes.windll.kernel32
                ERROR_ALREADY_EXISTS = 183
                handle = kernel32.CreateMutexW(None, False, name)
                last_err = kernel32.GetLastError()
                if handle:
                    self._handle = handle
                    if last_err == ERROR_ALREADY_EXISTS:
                        self._already_running = True
            except Exception as exc:
                logger.debug("Single-instance mutex check failed: %s", exc)

    @property
    def already_running(self) -> bool:
        return self._already_running

    def release(self) -> None:
        if os.name == "nt" and self._handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


def _focus_existing_window(title_substring: str = "KAI") -> bool:
    """Attempts to bring an already-running KAI CRM window to the foreground on Windows."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        found_hwnd = None

        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _callback(hwnd, _lparam):
            nonlocal found_hwnd
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    if title_substring in buf.value and "CRM" in buf.value:
                        found_hwnd = hwnd
                        return False
            return True

        user32.EnumWindows(EnumWindowsProc(_callback), 0)
        if found_hwnd:
            user32.ShowWindow(found_hwnd, SW_RESTORE)
            user32.SetForegroundWindow(found_hwnd)
            return True
    except Exception:
        pass
    return False


def _open_path_in_os(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            webbrowser.open(path.as_uri())
    except Exception as exc:
        logger.warning("Failed to open %s: %s", path, exc)


def run_headless_smoke_test() -> int:
    """
    Boots the real bundled FastAPI + Next.js + Gateway stack without GUI, runs
    end-to-end HTTP + auth + CRM verification checks, and shuts down cleanly.
    """
    import http.cookiejar

    stack = DesktopStackManager(ENV_INFO)
    results = {"version": APP_VERSION, "checks": {}, "passed": False}

    try:
        stack.start()
        ready = stack.wait_until_ready(timeout_seconds=45.0)
        results["app_origin"] = stack.app_origin
        results["next_origin"] = stack.next_origin
        results["checks"]["servers_ready"] = ready
        if not ready:
            results["error"] = stack.startup_error
            print(json.dumps(results, indent=2))
            return 1

        # 1. Gateway status
        with urllib.request.urlopen(f"{stack.app_origin}/__desktop/status", timeout=5) as r:
            status_body = json.loads(r.read().decode("utf-8"))
            results["checks"]["gateway_status"] = (
                r.status == 200 and status_body.get("backend") == "ok" and status_body.get("frontend") == "ok"
            )

        # 2. FastAPI health via unified origin
        with urllib.request.urlopen(f"{stack.app_origin}/api/v1/health", timeout=5) as r:
            health_body = json.loads(r.read().decode("utf-8"))
            results["checks"]["backend_health"] = (
                r.status == 200 and health_body.get("status") == "healthy" and health_body.get("databaseConnected") is True
            )

        # 3. Next.js /portal/login SSR page via unified origin
        with urllib.request.urlopen(f"{stack.app_origin}/portal/login", timeout=10) as r:
            html_body = r.read().decode("utf-8", errors="replace")
            results["checks"]["portal_login_ssr"] = r.status == 200 and "KAI" in html_body

        # 4. Unauthenticated /portal/crm redirects cleanly to same app_origin (not next_port)
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        no_redir_opener = urllib.request.build_opener(_NoRedirect)
        try:
            no_redir_opener.open(f"{stack.app_origin}/portal/crm", timeout=10)
            results["checks"]["portal_crm_redirect"] = False
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location", "")
            results["checks"]["portal_crm_redirect"] = (
                e.code in (302, 307)
                and "/portal/login" in loc
                and f":{stack.next_port}" not in loc
            )
            results["portal_crm_redirect_location"] = loc

        # 5. Operator login + cookie jar + authenticated CRM clients + drafts read
        cj = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        login_payload = json.dumps({
            "email": os.environ.get("ADMIN_EMAIL", "admin@kaiwellnessretreats.com"),
            "password": os.environ.get("ADMIN_PASSWORD", "kai_admin_2026"),
        }).encode("utf-8")
        login_req = urllib.request.Request(
            f"{stack.app_origin}/api/auth/operator/login",
            data=login_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(login_req, timeout=10) as r:
            login_data = json.loads(r.read().decode("utf-8"))
            results["checks"]["operator_login"] = r.status == 200 and bool(login_data.get("csrf_token"))

        with opener.open(f"{stack.app_origin}/api/v1/sidecar/crm/clients", timeout=10) as r:
            results["checks"]["crm_clients_api"] = r.status == 200

        with opener.open(f"{stack.app_origin}/api/v1/drafts", timeout=10) as r:
            results["checks"]["drafts_api"] = r.status == 200

        # 6. Authenticated /portal/crm SSR page loads 200 through proxy.ts
        with opener.open(f"{stack.app_origin}/portal/crm", timeout=10) as r:
            crm_html = r.read().decode("utf-8", errors="replace")
            results["checks"]["portal_crm_authenticated_ssr"] = r.status == 200 and len(crm_html) > 1000

        # 7. Public footer static asset (/grand-travel-logo.png) served through gateway
        with opener.open(f"{stack.app_origin}/grand-travel-logo.png", timeout=5) as r:
            logo_bytes = r.read()
            results["checks"]["static_asset_logo"] = r.status == 200 and len(logo_bytes) > 1000

        results["passed"] = all(results["checks"].values())
        print(json.dumps(results, indent=2))
        return 0 if results["passed"] else 1
    except Exception as exc:
        results["error"] = f"{exc}\n{traceback.format_exc()}"
        print(json.dumps(results, indent=2))
        return 1
    finally:
        stack.stop()


def run_gui() -> int:
    """Launches the native Edge WebView2 desktop window for KAI Sanctuary CRM."""
    guard = _SingleInstanceGuard()
    if guard.already_running:
        logger.info("Another instance of KAI Sanctuary CRM is already running.")
        if not _focus_existing_window("KAI"):
            runtime_url_file = ENV_INFO["data_dir"] / "runtime_url.txt"
            if runtime_url_file.is_file():
                url = runtime_url_file.read_text(encoding="utf-8").strip()
                if url.startswith("http://127.0.0.1:"):
                    webbrowser.open(f"{url}/portal/crm")
        return 0

    import webview
    from webview.menu import Menu, MenuAction, MenuSeparator

    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    webview.settings["SHOW_DEFAULT_MENUS"] = True

    stack = DesktopStackManager(ENV_INFO)
    runtime_url_file = ENV_INFO["data_dir"] / "runtime_url.txt"
    window_holder: dict = {"window": None}

    def _cleanup() -> None:
        try:
            if runtime_url_file.is_file():
                runtime_url_file.unlink(missing_ok=True)
        except Exception:
            pass
        stack.stop()
        guard.release()

    atexit.register(_cleanup)

    def _nav(path: str) -> None:
        win = window_holder.get("window")
        if win is not None:
            win.load_url(f"{stack.app_origin}{path}")

    def _reload() -> None:
        win = window_holder.get("window")
        if win is not None:
            win.evaluate_js("window.location.reload()")

    def _back() -> None:
        win = window_holder.get("window")
        if win is not None:
            win.evaluate_js("window.history.back()")

    def _forward() -> None:
        win = window_holder.get("window")
        if win is not None:
            win.evaluate_js("window.history.forward()")

    def _toggle_fullscreen() -> None:
        win = window_holder.get("window")
        if win is not None:
            win.toggle_fullscreen()

    def _open_in_browser() -> None:
        win = window_holder.get("window")
        current = None
        if win is not None:
            try:
                current = win.get_current_url()
            except Exception:
                current = None
        target = current if (current and current.startswith("http://127.0.0.1:")) else f"{stack.app_origin}/portal/crm"
        webbrowser.open(target)

    def _exit_app() -> None:
        win = window_holder.get("window")
        if win is not None:
            win.destroy()

    app_menu = [
        Menu(
            "CRM",
            [
                MenuAction("Sovereign CRM", lambda: _nav("/portal/crm")),
                MenuAction("Operations Dashboard", lambda: _nav("/portal")),
                MenuAction("Action Review Queue", lambda: _nav("/portal/drafts")),
                MenuAction("Calendar & Capacity", lambda: _nav("/portal/calendar")),
                MenuAction("Travel & Logistics", lambda: _nav("/portal/travel-logistics")),
                MenuAction("Concierge Inbox", lambda: _nav("/portal/emails")),
                MenuAction("Vendors & Partners", lambda: _nav("/portal/vendors")),
                MenuAction("Reconciliation & Billing", lambda: _nav("/portal/reconciliation")),
                MenuSeparator(),
                MenuAction("Public Website Preview", lambda: _nav("/")),
                MenuAction("Guest Companion Portal", lambda: _nav("/my-retreat/login")),
                MenuSeparator(),
                MenuAction("Exit", _exit_app),
            ],
        ),
        Menu(
            "View",
            [
                MenuAction("Reload", _reload),
                MenuAction("Back", _back),
                MenuAction("Forward", _forward),
                MenuSeparator(),
                MenuAction("Toggle Fullscreen", _toggle_fullscreen),
            ],
        ),
        Menu(
            "Tools",
            [
                MenuAction("Open in Web Browser", _open_in_browser),
                MenuSeparator(),
                MenuAction("Open Data & Config Folder", lambda: _open_path_in_os(ENV_INFO["data_dir"])),
                MenuAction("Open Configuration (.env)", lambda: _open_path_in_os(ENV_INFO["config_env_path"])),
                MenuAction("Open Diagnostics Log", lambda: _open_path_in_os(ENV_INFO["log_path"])),
            ],
        ),
    ]

    splash_html = render_splash_html(ENV_INFO.get("logo_png_path"))

    window = webview.create_window(
        title=f"{APP_NAME} — KAI Wellness Retreats",
        html=splash_html,
        width=1440,
        height=900,
        min_size=(1024, 680),
        resizable=True,
        background_color="#FAF7F2",
        text_select=True,
        zoomable=True,
        menu=app_menu,
    )
    window_holder["window"] = window

    def _boot_and_navigate(win) -> None:
        try:
            win.evaluate_js(
                "var el=document.getElementById('status-text'); if(el) el.textContent='Starting Sovereign CRM database & API engine...';"
            )
            stack.start()
            win.evaluate_js(
                "var el=document.getElementById('status-text'); if(el) el.textContent='Launching KAI Sanctuary CRM workspace...';"
            )
            if stack.wait_until_ready(timeout_seconds=45.0):
                runtime_url_file.write_text(stack.app_origin, encoding="utf-8")
                logger.info("Navigating desktop window to %s/portal/crm", stack.app_origin)
                win.load_url(f"{stack.app_origin}/portal/crm")
            else:
                err_msg = stack.startup_error or "Unknown startup error."
                logger.error("Desktop startup failed: %s", err_msg)
                win.load_html(render_error_html(err_msg, ENV_INFO["log_path"]))
        except Exception as exc:
            logger.exception("Unhandled exception during desktop boot: %s", exc)
            win.load_html(render_error_html(f"{exc}\n\n{traceback.format_exc()}", ENV_INFO["log_path"]))

    icon_str = str(ENV_INFO["icon_path"]) if ENV_INFO.get("icon_path") else None
    try:
        webview.start(
            func=_boot_and_navigate,
            args=(window,),
            gui="edgechromium" if os.name == "nt" else None,
            private_mode=False,
            storage_path=str(ENV_INFO["webview_data_dir"]),
            icon=icon_str,
            menu=app_menu,
        )
    finally:
        _cleanup()

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="KAI Wellness Retreats — Sovereign CRM Desktop App")
    parser.add_argument(
        "--headless-smoke-test",
        action="store_true",
        help="Start embedded backend + frontend without GUI, run HTTP/auth/CRM checks, and exit.",
    )
    parser.add_argument(
        "--open-data-dir",
        action="store_true",
        help="Open the persistent CRM data & configuration directory and exit.",
    )
    args = parser.parse_args()

    if args.open_data_dir:
        _open_path_in_os(ENV_INFO["data_dir"])
        return 0

    if args.headless_smoke_test:
        return run_headless_smoke_test()

    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
