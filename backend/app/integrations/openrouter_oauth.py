from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from app.core.config import Settings
from app.core.secrets import set_secret_in_keyring
from app.core.security import SecurityError, validate_remote_provider_url

OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_EXCHANGE_URL = "https://openrouter.ai/api/v1/auth/keys"
PKCE_TTL_SECONDS = 600
MAX_PENDING_PKCE = 32


@dataclass
class PendingPkce:
    state: str
    code_verifier: str
    callback_url: str
    created_at: float


class OpenRouterOAuthManager:
    """Official OpenRouter PKCE OAuth flow returning a scoped user-controlled API key."""

    def __init__(self) -> None:
        self._pending: dict[str, PendingPkce] = {}

    def _prune(self) -> None:
        cutoff = time.monotonic() - PKCE_TTL_SECONDS
        expired = [k for k, v in self._pending.items() if v.created_at < cutoff]
        for k in expired:
            del self._pending[k]

    def begin(self, callback_url: str) -> dict[str, str]:
        self._prune()
        if len(self._pending) >= MAX_PENDING_PKCE:
            oldest_key = min(self._pending, key=lambda k: self._pending[k].created_at)
            del self._pending[oldest_key]
        safe_cb = validate_remote_provider_url(callback_url, allow_loopback_http=True)
        # Generate RFC 7636 verifier & S256 challenge
        verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        state = secrets.token_urlsafe(24)

        self._pending[state] = PendingPkce(
            state=state,
            code_verifier=verifier,
            callback_url=safe_cb,
            created_at=time.monotonic(),
        )
        # Pass clean path-only callback_url and top-level state per OpenRouter OAuth docs
        query = urlencode(
            {
                "callback_url": safe_cb,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
            }
        )
        auth_url = f"{OPENROUTER_AUTH_URL}?{query}"
        return {
            "auth_url": auth_url,
            "state": state,
            "callback_url": safe_cb,
            "expires_in_seconds": str(PKCE_TTL_SECONDS),
        }

    async def exchange(self, code: str, state: str, settings: Settings) -> dict[str, str | bool]:
        self._prune()
        pending = self._pending.pop(state, None)
        if not pending:
            raise SecurityError("Invalid or expired OAuth state. Start Connect OpenRouter again.")
        if not code.strip():
            raise ValueError("Missing authorization code.")

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(min(20.0, settings.nexora_provider_timeout_seconds)),
            follow_redirects=False,
        ) as client:
            resp = await client.post(
                OPENROUTER_EXCHANGE_URL,
                json={
                    "code": code.strip(),
                    "code_verifier": pending.code_verifier,
                    "code_challenge_method": "S256",
                },
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"OpenRouter key exchange failed (HTTP {resp.status_code}).")
        data = resp.json()
        api_key = str(data.get("key") or "").strip()
        if not api_key:
            raise RuntimeError("OpenRouter did not return an API key.")
        await asyncio.to_thread(set_secret_in_keyring, "openrouter", api_key)
        return {
            "connected": True,
            "provider": "openrouter",
            "storage": "keyring",
            "label": str(data.get("label") or "OpenRouter Key"),
        }
