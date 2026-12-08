"""Runtime configuration. All overrides via env vars."""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
BACKEND_DIR = APP_DIR.parent
REPO_ROOT = BACKEND_DIR.parent

DATA_DIR = Path(os.getenv("KRONOS_DATA_DIR", str(REPO_ROOT / "data")))
DB_PATH = DATA_DIR / "kronos.db"
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DB_PATH.as_posix()}")

TIMEZONE = os.getenv("TZ", "Europe/Madrid")
# An ISO instant ("2026-11-04T10:12:00+01:00") that freezes "now" for a disposable instance: the
# screenshot baselines and the demo GIF need the same "today" every day. Never set in a real one.
FIXED_NOW = os.getenv("KRONOS_NOW", "")

STATIC_DIR = BACKEND_DIR / "static"
TEMPLATES_DIR = APP_DIR / "templates"

# Default fallbacks; real values live in the `settings` table and are editable via API.
DEFAULT_DAILY_TARGET_HOURS = 8.0
DEFAULT_CUMULATIVE_START_DATE = "2025-01-01"


# ── Sign-in ──────────────────────────────────────────────────────────────────────────────────
# Off by default: Kronos then behaves exactly as a single-user app on a trusted network (no
# login, no cookies). These are read on every call, not frozen at import, so a test (or an
# operator restarting with a new environment) sees the value that is set now.


def _env_flag(name: str, default: str) -> str:
    return os.getenv(name, default).strip().lower()


def auth_enabled() -> bool:
    """``KRONOS_AUTH=on`` (or ``true`` / ``1`` / ``yes``) turns the sign-in on."""
    return _env_flag("KRONOS_AUTH", "off") in ("on", "true", "1", "yes")


def auth_cookie_secure_mode() -> str:
    """``auto`` (Secure when the request arrived over HTTPS), ``true`` or ``false``."""
    mode = _env_flag("KRONOS_COOKIE_SECURE", "auto")
    if mode in ("1", "yes", "on"):
        return "true"
    if mode in ("0", "no", "off"):
        return "false"
    return mode if mode in ("auto", "true", "false") else "auto"


def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "") or default)
    except ValueError:
        return default
    return value if value > 0 else default


def auth_session_days() -> float:
    """A browser session ends this many days after sign-in, whatever happens (default 30)."""
    return _env_float("KRONOS_SESSION_DAYS", 30.0)


def auth_session_idle_days() -> float:
    """A browser session unused for this many days ends early (default 7)."""
    return _env_float("KRONOS_SESSION_IDLE_DAYS", 7.0)


def auth_setup_code_override() -> str:
    """A fixed one-time setup code (``KRONOS_SETUP_CODE``); empty means a random one."""
    return os.getenv("KRONOS_SETUP_CODE", "").strip()


def auth_trusted_origins() -> set[str]:
    """Extra ``scheme://host[:port]`` origins allowed to send writes (``KRONOS_TRUSTED_ORIGINS``,
    comma separated), for a proxy that does not pass the original ``Host`` header on."""
    raw = os.getenv("KRONOS_TRUSTED_ORIGINS", "")
    return {o.strip().rstrip("/").lower() for o in raw.split(",") if o.strip()}


# ── The key that encrypts the authenticator secret ───────────────────────────────────────────
# Kept out of the database on purpose: a copy of kronos.db alone does not reveal the secret.
# ``KRONOS_SECRET_KEY`` (the key itself, e.g. from a Docker secret) wins; otherwise the key file
# at ``KRONOS_SECRET_KEY_FILE``. Its default, ``<repo>/keys/kronos.key``, is /app/keys/kronos.key
# in the container, where docker-compose mounts a volume of its own (kronos-keys), apart from the
# data.


def auth_secret_key_env() -> str:
    return os.getenv("KRONOS_SECRET_KEY", "").strip()


def auth_secret_key_file() -> Path:
    raw = os.getenv("KRONOS_SECRET_KEY_FILE", "").strip()
    return Path(raw) if raw else REPO_ROOT / "keys" / "kronos.key"
