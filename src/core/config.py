"""Configuration management for .env secrets and YAML config sections."""

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_DIR = PROJECT_ROOT / "config"

VALID_SECTIONS = frozenset({"settings", "filters", "profile"})
_ENV_PATH = PROJECT_ROOT / ".env"

if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH, override=False)


class EnvSettings(BaseModel):
    """Environment-backed credentials and dashboard network settings."""

    anthropic_api_key: str = ""
    apify_api_token: str = ""
    imap_host: str = "imap.gmail.com"
    imap_user: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8000


def get_env_settings() -> EnvSettings:
    """Reload .env if present and return current environment settings."""
    if _ENV_PATH.exists():
        load_dotenv(_ENV_PATH, override=True)

    raw_port = os.getenv("DASHBOARD_PORT", "8000").strip() or "8000"
    try:
        dashboard_port = int(raw_port)
    except ValueError:
        dashboard_port = 8000

    return EnvSettings(
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        apify_api_token=os.getenv("APIFY_API_TOKEN", ""),
        imap_host=os.getenv("IMAP_HOST", "imap.gmail.com") or "imap.gmail.com",
        imap_user=os.getenv("IMAP_USER", ""),
        imap_password=os.getenv("IMAP_PASSWORD", ""),
        imap_folder=os.getenv("IMAP_FOLDER", "INBOX") or "INBOX",
        dashboard_host=os.getenv("DASHBOARD_HOST", "127.0.0.1") or "127.0.0.1",
        dashboard_port=dashboard_port,
    )


def _validate_section(section: str) -> Path:
    """Validate YAML config section name and return its file path."""
    if section not in VALID_SECTIONS:
        raise ValueError(
            f"Invalid config section '{section}'. Expected one of: {sorted(VALID_SECTIONS)}"
        )
    return CONFIG_DIR / f"{section}.yaml"


def load_yaml_section(section: str) -> dict[str, Any]:
    """Load a YAML configuration section (settings, filters, or profile)."""
    path = _validate_section(section)
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        loaded = yaml.safe_load(f)
    return loaded if isinstance(loaded, dict) else {}


def save_yaml_section(section: str, data: dict[str, Any]) -> None:
    """Persist a YAML configuration section cleanly in UTF-8."""
    path = _validate_section(section)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(
            data,
            f,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        )


def _is_anthropic_configured(api_key: str) -> bool:
    """Return True when an Anthropic API key is set and not the example placeholder."""
    cleaned = api_key.strip()
    return bool(cleaned) and "TU_CLAVE" not in cleaned


def load_taste_profile() -> dict[str, Any]:
    """Load the learned user taste profile from config/taste_profile.yaml if present."""
    path = CONFIG_DIR / "taste_profile.yaml"
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        loaded = yaml.safe_load(f)
    return loaded if isinstance(loaded, dict) else {}


def load_all_config() -> dict[str, Any]:
    """Load all YAML config sections along with env configuration flags."""
    env = get_env_settings()
    return {
        "settings": load_yaml_section("settings"),
        "filters": load_yaml_section("filters"),
        "profile": load_yaml_section("profile"),
        "env_configured": {
            "anthropic": _is_anthropic_configured(env.anthropic_api_key),
            "apify": bool(env.apify_api_token.strip()),
            "imap": bool(env.imap_user.strip() and env.imap_password.strip()),
        },
    }
