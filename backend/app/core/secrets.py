from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Literal

from app.core.config import Settings

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "nexora-friday-edition"

SECRET_ENV_MAP: dict[str, str] = {
    "nvidia": "NVIDIA_API_KEY",
    "groq": "GROQ_API_KEY",
    "cloudflare": "CLOUDFLARE_API_TOKEN",
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "custom_openai": "CUSTOM_OPENAI_API_KEY",
    "brave_search": "BRAVE_SEARCH_API_KEY",
    "video_provider": "VIDEO_PROVIDER_API_KEY",
    "github": "GITHUB_TOKEN",
    "vercel": "VERCEL_TOKEN",
    "netlify": "NETLIFY_TOKEN",
}

SecretSource = Literal["env", "keyring", "none"]


@dataclass(frozen=True)
class SecretStatus:
    name: str
    configured: bool
    source: SecretSource


def _keyring_module():
    try:
        import keyring
        return keyring
    except Exception:
        return None


def get_secret(name: str, settings: Settings) -> tuple[str | None, SecretSource]:
    """Read secret strictly server-side: env / Settings first, then OS keyring."""
    env_key = SECRET_ENV_MAP.get(name)
    if not env_key:
        raise ValueError(f"Unknown secret slot: {name}")

    # Prefer process environment / pydantic settings (.env)
    env_val = os.environ.get(env_key, "").strip()
    if env_val:
        return env_val, "env"

    settings_attr = env_key.lower()
    cfg_val = str(getattr(settings, settings_attr, "") or "").strip()
    if cfg_val:
        return cfg_val, "env"

    # Fall back to OS Credential Manager (never plaintext SQLite)
    kr = _keyring_module()
    if kr is not None:
        try:
            stored = kr.get_password(KEYRING_SERVICE, name)
            if stored and stored.strip():
                return stored.strip(), "keyring"
        except Exception as exc:
            logger.warning("Keyring read failed", extra={"extra_data": {"slot": name, "err": str(exc)}})

    return None, "none"


def get_secret_status(name: str, settings: Settings) -> SecretStatus:
    val, src = get_secret(name, settings)
    return SecretStatus(name=name, configured=bool(val), source=src)


def set_secret_in_keyring(name: str, value: str) -> None:
    """Persist secret strictly in OS Credential Manager (e.g. Windows Credential Manager)."""
    if name not in SECRET_ENV_MAP:
        raise ValueError(f"Unknown secret slot: {name}")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Secret value cannot be empty.")
    kr = _keyring_module()
    if kr is None:
        raise RuntimeError("OS keyring backend is unavailable on this host. Set the key in .env instead.")
    kr.set_password(KEYRING_SERVICE, name, cleaned)


def delete_secret_from_keyring(name: str) -> bool:
    if name not in SECRET_ENV_MAP:
        raise ValueError(f"Unknown secret slot: {name}")
    kr = _keyring_module()
    if kr is None:
        return False
    try:
        kr.delete_password(KEYRING_SERVICE, name)
        return True
    except Exception:
        return False
