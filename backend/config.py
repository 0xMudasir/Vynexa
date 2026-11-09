"""
Configuration for Vynexa.

Two sources, and only two:
  - Environment variables (secrets and runtime switches), loaded from `.env`
    when present. See `.env.example` for the full list.
  - `config/business.json` (business-specific values: name, hours,
    technicians, service area, ...). No other module hard-codes these.

Import this module before anything that reads env vars at import time.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUSINESS_CONFIG_PATH = PROJECT_ROOT / "config" / "business.json"

# Real environment variables win over .env (override=False), so a hosting
# platform's settings and test fixtures are never clobbered by a local file.
load_dotenv(PROJECT_ROOT / ".env", override=False)


# ------------------------------------------------------------------ env helpers


def env(name: str, default: str = "") -> str:
    """Read an env var, stripped. Empty string counts as unset."""
    value = (os.getenv(name) or "").strip()
    return value or default


def env_bool(name: str, default: bool = False) -> bool:
    value = env(name)
    if not value:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def database_path() -> Path:
    """DATABASE_PATH, resolved against the project root when relative.
    Read on every call so tests can point it at a temp file."""
    path = Path(env("DATABASE_PATH", "data/vynexa.db"))
    return path if path.is_absolute() else PROJECT_ROOT / path


def admin_password() -> str:
    return env("ADMIN_PASSWORD")


_warned_legacy_key = False


def llm_api_key() -> str:
    """LLM_API_KEY, or the legacy GROQ_API_KEY name from older .env files."""
    global _warned_legacy_key
    key = env("LLM_API_KEY")
    if key:
        return key
    legacy = env("GROQ_API_KEY")
    if legacy and not _warned_legacy_key:
        _warned_legacy_key = True
        import logging
        logging.getLogger("vynexa.config").warning(
            "GROQ_API_KEY is deprecated; rename it to LLM_API_KEY in your .env."
        )
    return legacy


# ------------------------------------------------------------- business config

_REQUIRED_KEYS = (
    "business_name", "tagline", "timezone", "hours", "slot_minutes",
    "booking_horizon_days", "technicians", "emergency_buffer_slots_per_day",
    "emergency_callback_minutes", "emergency_phone", "avg_job_value_usd",
    "service_zips", "service_cities",
)


class ConfigError(RuntimeError):
    pass


def load_business(path: Path = BUSINESS_CONFIG_PATH) -> dict[str, Any]:
    """Load and validate a business config file."""
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError as e:
        raise ConfigError(f"Business config not found: {path}") from e
    except json.JSONDecodeError as e:
        raise ConfigError(f"Business config is not valid JSON ({path}): {e}") from e

    missing = [k for k in _REQUIRED_KEYS if k not in data]
    if missing:
        raise ConfigError(f"Business config {path} is missing keys: {', '.join(missing)}")
    if not data["technicians"]:
        raise ConfigError("Business config needs at least one technician.")
    return data


@lru_cache(maxsize=1)
def business() -> dict[str, Any]:
    """The active business config (cached for the life of the process)."""
    return load_business()


def public_business() -> dict[str, Any]:
    """The subset of the business config that is safe to send to browsers."""
    b = business()
    return {
        "business_name": b["business_name"],
        "tagline": b["tagline"],
        "location": b.get("location", ""),
        "timezone": b["timezone"],
    }
