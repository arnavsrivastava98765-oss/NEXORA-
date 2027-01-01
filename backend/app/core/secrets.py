from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from app.core.config import Settings

logger = logging.getLogger(__name__)

_request_secret_overrides: ContextVar[dict[str, str] | None] = ContextVar(
    "nexora_request_secret_overrides", default=None
)


@contextmanager
def use_request_secrets(overrides: dict[str, str] | None) -> Iterator[None]:
    """Scope decrypted per-user BYOK secrets to the current async request/task only."""
    if not overrides:
        yield
        return
    token = _request_secret_overrides.set(dict(overrides))
    try:
        yield
    finally:
        try:
            _request_secret_overrides.reset(token)
        except ValueError:
            _request_secret_overrides.set(None)

KEYRING_SERVICE = "nexora-friday-edition"

SECRET_ENV_MAP: dict[str, str] = {
    "nvidia": "NVIDIA_API_KEY",
    "groq": "GROQ_API_KEY",
    "cloudflare": "CLOUDFLARE_API_TOKEN",
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "gemini_cloud": "GEMINI_CLOUD_API_KEY",
    "sarvam": "SARVAM_API_KEY",
    "apinex": "APINEX_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "custom_openai": "CUSTOM_OPENAI_API_KEY",
    "brave_search": "BRAVE_SEARCH_API_KEY",
    "video_provider": "VIDEO_PROVIDER_API_KEY",
    "github": "GITHUB_TOKEN",
    "vercel": "VERCEL_TOKEN",
    "netlify": "NETLIFY_TOKEN",
}

# Common alternate env var names checked ONLY if the primary slot is empty (zero secret logging).
SECRET_ENV_ALIASES: dict[str, tuple[str, ...]] = {
    "nvidia": ("NVIDIA_KEY",),
    "groq": ("GROQ_KEY", "GROQ_API_KEYS", "GROQCLOUD_API_KEY", "GROQ_CLOUD_API_KEY"),
    "openai": ("OPEN_AI_API_KEY", "OPENAI_KEY", "OPEN_AI_KEY"),
    "gemini": ("GOOGLE_API_KEY", "GEMINI_KEY"),
    "gemini_cloud": (
        "GEMINI_CLOUDAPIKEY",
        "GEMINI_CLOUD_KEY",
        "VERTEX_AI_API_KEY",
        "VERTEX_API_KEY",
        "GCP_GEMINI_API_KEY",
        "GOOGLE_CLOUD_API_KEY",
    ),
    "openrouter": ("OPEN_ROUTER_API_KEY", "OPENROUTER_KEY"),
    "anthropic": ("CLAUDE_API_KEY", "ANTHROPIC_KEY"),
    "sarvam": (
        "SARVAM_KEY",
        "SARVAM_AI_KEYS",
        "INDUS_SARVAM_API_KEY",
        "INDUS_API_KEY",
        "SARVAM_SUBSCRIPTION_KEY",
    ),
    "apinex": ("APINEX_KEY", "APINEX_KEYS"),
    "deepseek": (
        "DEEPSEEK_KEY",
        "DEEPSEEK_API_KEYS",
        "DEEP_SEEK_API_KEY",
        "DEEPSEEK_AI_KEY",
        "DEEPSEEK_AI_KEYS",
    ),
    "cloudflare": (
        "CLOUDFLARE_API_KEY",
        "CLOUDFLARE_KEY",
        "CLOUDFLARE_TOKEN",
        "CF_API_TOKEN",
        "CF_API_KEY",
        "WORKERS_AI_TOKEN",
        "CLOUDFLARE_AI_TOKEN",
    ),
    "custom_openai": ("CUSTOM_API_KEY",),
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


def _clean_secret_value(raw: str) -> str:
    """Strip surrounding whitespace and accidental matching outer quotes pasted into env UIs."""
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
        val = val[1:-1].strip()
    return val


# Safe fuzzy env-name matching so slight naming typos (e.g. GROQ_API_KEYS, GEMINI_CLOUDAPIKEY)
# auto-connect immediately without waiting for code changes. Zero secret values ever logged.
_SLOT_FUZZY_MATCHERS: dict[str, tuple[tuple[str, ...], ...]] = {
    "gemini_cloud": (("GEMINI", "CLOUD"), ("VERTEX",), ("GCP", "GEMINI"), ("GOOGLE", "CLOUD", "API")),
    "gemini": (("GEMINI",), ("GOOGLE_GEMINI",), ("GOOGLE_AI",)),
    "openai": (("OPENAI",), ("OPEN_AI",)),
    "nvidia": (("NVIDIA",),),
    "groq": (("GROQ",),),
    "openrouter": (("OPENROUTER",), ("OPEN_ROUTER",)),
    "anthropic": (("ANTHROPIC",), ("CLAUDE",)),
    "sarvam": (("SARVAM",), ("INDUS",)),
    "apinex": (("APINEX",),),
    "deepseek": (("DEEPSEEK",), ("DEEP_SEEK",)),
    "cloudflare": (("CLOUDFLARE",), ("CF_API",)),
}
_SLOT_FUZZY_EXCLUDE: dict[str, tuple[str, ...]] = {
    "gemini": ("CLOUD", "VERTEX", "GCP"),
    "openai": ("CUSTOM_",),
}
_FUZZY_DENY = (
    "SECRET",
    "PASS",
    "PWD",
    "DATABASE",
    "POSTGRES",
    "VERCEL",
    "NEXORA",
    "ACCOUNT_ID",
    "BASE_URL",
    "_URL",
    "_NAME",
    "CLOUDFLARE_ID",
)


def _find_fuzzy_env_match(slot: str) -> tuple[str, str] | None:
    groups = _SLOT_FUZZY_MATCHERS.get(slot)
    if not groups:
        return None
    slot_deny = _SLOT_FUZZY_EXCLUDE.get(slot, ())
    for raw_k, raw_v in os.environ.items():
        ku = raw_k.upper()
        if any(d in ku for d in _FUZZY_DENY):
            continue
        if slot_deny and any(d in ku for d in slot_deny):
            continue
        if any(all(tok in ku for tok in grp) for grp in groups):
            cleaned = _clean_secret_value(raw_v)
            if cleaned:
                return raw_k, cleaned
    return None


def _find_fuzzy_env_secret(slot: str) -> str:
    found = _find_fuzzy_env_match(slot)
    return found[1] if found else ""


def get_matched_env_name(name: str, settings: Settings) -> str | None:
    """Return ONLY the env var name matched for a slot (never returns any secret value)."""
    env_key = SECRET_ENV_MAP.get(name)
    if not env_key:
        return None
    if _clean_secret_value(os.environ.get(env_key, "")):
        return env_key
    cfg_val = _clean_secret_value(str(getattr(settings, env_key.lower(), "") or ""))
    if cfg_val:
        return f"settings:{env_key}"
    for alias in SECRET_ENV_ALIASES.get(name, ()):
        if _clean_secret_value(os.environ.get(alias, "")):
            return alias
    fuzzy = _find_fuzzy_env_match(name)
    return fuzzy[0] if fuzzy else None


def get_secret(name: str, settings: Settings) -> tuple[str | None, SecretSource]:
    """Read secret strictly server-side: env / Settings first, then OS keyring."""
    env_key = SECRET_ENV_MAP.get(name)
    if not env_key:
        raise ValueError(f"Unknown secret slot: {name}")

    # Per-user decrypted BYOK override (request-scoped ContextVar; never mutates os.environ)
    user_map = _request_secret_overrides.get()
    if user_map and name in user_map:
        cleaned = _clean_secret_value(user_map[name])
        if cleaned:
            return cleaned, "env"

    # Prefer process environment / pydantic settings (.env)
    env_val = _clean_secret_value(os.environ.get(env_key, ""))
    if env_val:
        return env_val, "env"

    settings_attr = env_key.lower()
    cfg_val = _clean_secret_value(str(getattr(settings, settings_attr, "") or ""))
    if cfg_val:
        return cfg_val, "env"

    # Check documented alternate env names (e.g. OPEN_AI_API_KEY, OPENAI_KEY, GOOGLE_API_KEY)
    for alias in SECRET_ENV_ALIASES.get(name, ()):
        alias_val = _clean_secret_value(os.environ.get(alias, ""))
        if alias_val:
            return alias_val, "env"

    # Safe fuzzy token match so future keys with slightly varied env names auto-connect!
    fuzzy_val = _find_fuzzy_env_secret(name)
    if fuzzy_val:
        return fuzzy_val, "env"

    # Fall back to OS Credential Manager (never plaintext SQLite)
    kr = _keyring_module()
    if kr is not None:
        try:
            stored = kr.get_password(KEYRING_SERVICE, name)
            cleaned_kr = _clean_secret_value(stored or "")
            if cleaned_kr:
                return cleaned_kr, "keyring"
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
    env_var = SECRET_ENV_MAP[name]
    if os.environ.get("VERCEL") == "1":
        raise RuntimeError(
            f"Cloud deployments do not have an OS keyring. Add {env_var} in Vercel → Settings → Environment Variables, then Redeploy."
        )
    kr = _keyring_module()
    if kr is None:
        raise RuntimeError(f"OS keyring backend is unavailable on this host. Set {env_var} in .env instead.")
    try:
        kr.set_password(KEYRING_SERVICE, name, cleaned)
    except Exception as exc:
        raise RuntimeError(
            f"OS keyring is unavailable here. Set {env_var} as an environment variable (or Vercel → Settings → Environment Variables), then restart/redeploy."
        ) from exc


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
