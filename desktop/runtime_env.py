"""
Runtime environment, directory layout, logging, and .env configuration for the
KAI Wellness Retreats self-contained desktop CRM executable.

IMPORTANT: Call `bootstrap_desktop_environment()` BEFORE importing `backend.main`
or `backend.config`, because Pydantic Settings and SQLAlchemy read environment
variables at module import time.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import sys
from typing import Dict, Optional


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


def get_app_root() -> Path:
    """Internal read-only bundle root (_internal in PyInstaller onedir, or repo root in dev)."""
    if is_frozen():
        return Path(sys._MEIPASS).resolve()
    return Path(__file__).resolve().parent.parent


def get_exe_dir() -> Path:
    """Directory containing KAI-CRM.exe (or repo root in dev)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    """Writable per-user persistent storage for SQLite DB, .env config, uploads, WebView2 profile, and logs."""
    override = os.environ.get("KAI_DATA_DIR")
    if override:
        base = Path(override).expanduser().resolve()
    elif os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local_app_data) / "KAI-CRM"
    else:
        base = Path.home() / ".local" / "share" / "kai-crm"

    for sub in ("", "logs", "uploads/guest_docs", "webview_data"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return base


def get_next_runtime_dir() -> Path:
    """Locates the bundled standalone Next.js server directory."""
    app_root = get_app_root()
    candidates = [
        app_root / "next_runtime",
        get_exe_dir() / "next_runtime",
        app_root / ".next" / "standalone",
    ]
    for candidate in candidates:
        if (candidate / "server.js").is_file():
            return candidate
    return candidates[0]


def get_node_binary(next_runtime_dir: Path) -> str:
    """Returns the bundled node.exe path if packaged, falling back to system node in dev."""
    bundled = next_runtime_dir / ("node.exe" if os.name == "nt" else "node")
    if bundled.is_file():
        return str(bundled)
    return "node"


def get_icon_path() -> Optional[Path]:
    app_root = get_app_root()
    for candidate in (
        app_root / "desktop" / "kai-crm.ico",
        app_root / "kai-crm.ico",
        app_root / "public" / "favicon.ico",
        app_root / "app" / "favicon.ico",
    ):
        if candidate.is_file():
            return candidate
    return None


def get_logo_png_path() -> Optional[Path]:
    app_root = get_app_root()
    for candidate in (
        app_root / "desktop" / "kai-logo.png",
        app_root / "next_runtime" / "public" / "kai-logo.png",
        app_root / "public" / "kai-logo.png",
    ):
        if candidate.is_file():
            return candidate
    return None


def _parse_env_file(path: Path) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    if not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            parsed[key] = value
    return parsed


def _ensure_default_data_env(data_dir: Path, external_env: Dict[str, str]) -> Path:
    """
    Creates a persistent %LOCALAPPDATA%\\KAI-CRM\\.env on first launch with
    cryptographically unique per-installation secrets so sessions survive restarts.
    """
    data_env_path = data_dir / ".env"
    if data_env_path.is_file():
        return data_env_path

    db_path = (data_dir / "kai_sanctuary.db").resolve().as_posix()
    auth_secret = external_env.get("AUTH_SECRET_KEY") or secrets.token_urlsafe(48)
    webhook_secret = external_env.get("WEBHOOK_HMAC_SECRET") or secrets.token_urlsafe(48)
    whatsapp_verify = external_env.get("WHATSAPP_WEBHOOK_VERIFY_TOKEN") or secrets.token_urlsafe(32)
    admin_email = external_env.get("ADMIN_EMAIL") or "admin@kaiwellnessretreats.com"
    admin_password = external_env.get("ADMIN_PASSWORD") or "kai_admin_2026"
    database_url = external_env.get("DATABASE_URL") or f"sqlite:///{db_path}"

    lines = [
        "# KAI Sanctuary CRM — Desktop Configuration",
        "# Edit this file (or drop a .env file next to KAI-CRM.exe) and restart the app to apply changes.",
        "",
        f"ENVIRONMENT={external_env.get('ENVIRONMENT') or 'desktop'}",
        f"DATABASE_URL={database_url}",
        "",
        "# Initial Staff Administrator Login (change anytime from Staff Settings inside the CRM)",
        f"ADMIN_EMAIL={admin_email}",
        f"ADMIN_PASSWORD={admin_password}",
        "ADMIN_FULL_NAME=KAI Administrator",
        "",
        "# Auto-generated per-installation cryptographic secrets",
        f"AUTH_SECRET_KEY={auth_secret}",
        f"WEBHOOK_HMAC_SECRET={webhook_secret}",
        f"WHATSAPP_WEBHOOK_VERIFY_TOKEN={whatsapp_verify}",
        "",
        "# Optional: Add your Groq API key to enable AI Concierge & Voice Transcription",
        f"GROQ_API_KEY={external_env.get('GROQ_API_KEY', '')}",
        "",
        "# Optional: Add Resend or SMTP credentials for live email dispatch",
        f"ENABLE_LIVE_EMAIL_DISPATCH={external_env.get('ENABLE_LIVE_EMAIL_DISPATCH', 'false')}",
        f"RESEND_API_KEY={external_env.get('RESEND_API_KEY', '')}",
        "",
    ]
    data_env_path.write_text("\n".join(lines), encoding="utf-8")
    return data_env_path


def configure_logging(data_dir: Path) -> Path:
    """Configures rotating file logging and protects --noconsole builds from None stdout/stderr."""
    log_path = data_dir / "logs" / "kai-crm.log"

    # In PyInstaller --windowed/--noconsole mode, sys.stdout and sys.stderr are None.
    # Redirecting them to a safe UTF-8 stream avoids crashes in libraries calling .isatty() or .write().
    if sys.stdout is None or sys.stderr is None:
        stream_log = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = stream_log  # type: ignore[assignment]
        if sys.stderr is None:
            sys.stderr = stream_log  # type: ignore[assignment]

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in root_logger.handlers):
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root_logger.addHandler(file_handler)

    return log_path


def bootstrap_desktop_environment() -> dict:
    """
    Initializes writable directories, loads configuration, populates os.environ,
    switches cwd to DATA_DIR, and prepares logging.
    """
    app_root = get_app_root()
    exe_dir = get_exe_dir()
    data_dir = get_data_dir()
    log_path = configure_logging(data_dir)

    # Ensure bundle root is importable for `backend.*`
    if str(app_root) not in sys.path:
        sys.path.insert(0, str(app_root))

    # Optional portable override .env right next to KAI-CRM.exe (not used in dev repo root unless intended)
    portable_env_path = exe_dir / ".env"
    portable_env = _parse_env_file(portable_env_path) if is_frozen() and portable_env_path.is_file() else {}

    data_env_path = _ensure_default_data_env(data_dir, portable_env)
    data_env = _parse_env_file(data_env_path)

    # Precedence: OS env > portable .env next to exe > persistent DATA_DIR/.env
    merged: Dict[str, str] = {}
    merged.update(data_env)
    merged.update(portable_env)
    for key, value in merged.items():
        if key not in os.environ and value != "":
            os.environ[key] = value

    # Guarantee critical desktop defaults even if user cleared them from .env
    db_default = f"sqlite:///{(data_dir / 'kai_sanctuary.db').resolve().as_posix()}"
    os.environ.setdefault("DATABASE_URL", db_default)
    os.environ.setdefault("ENVIRONMENT", "desktop")
    os.environ.setdefault("KAI_GUEST_DOCS_DIR", str(data_dir / "uploads" / "guest_docs"))
    if not os.environ.get("AUTH_SECRET_KEY") or len(os.environ["AUTH_SECRET_KEY"]) < 32:
        os.environ["AUTH_SECRET_KEY"] = secrets.token_urlsafe(48)
    if not os.environ.get("WEBHOOK_HMAC_SECRET") or len(os.environ["WEBHOOK_HMAC_SECRET"]) < 32:
        os.environ["WEBHOOK_HMAC_SECRET"] = secrets.token_urlsafe(48)
    if not os.environ.get("WHATSAPP_WEBHOOK_VERIFY_TOKEN"):
        os.environ["WHATSAPP_WEBHOOK_VERIFY_TOKEN"] = secrets.token_urlsafe(32)

    # Disable global third-party Pydantic plugins (e.g. logfire) that inspect source files
    # and crash inside frozen PyInstaller binaries.
    os.environ.setdefault("PYDANTIC_DISABLE_PLUGINS", "__all__")

    # Point working directory to DATA_DIR so relative SQLite/uploads/pydantic .env work cleanly.
    os.chdir(data_dir)

    next_runtime_dir = get_next_runtime_dir()
    node_binary = get_node_binary(next_runtime_dir)

    return {
        "app_root": app_root,
        "exe_dir": exe_dir,
        "data_dir": data_dir,
        "log_path": log_path,
        "config_env_path": portable_env_path if portable_env else data_env_path,
        "next_runtime_dir": next_runtime_dir,
        "node_binary": node_binary,
        "icon_path": get_icon_path(),
        "logo_png_path": get_logo_png_path(),
        "webview_data_dir": data_dir / "webview_data",
    }
