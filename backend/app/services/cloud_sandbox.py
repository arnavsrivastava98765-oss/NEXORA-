from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import Settings
from app.core.logging import redact_string
from app.core.security import SecurityError, validate_remote_provider_url

logger = logging.getLogger(__name__)


@dataclass
class CloudSandboxStatus:
    configured: bool
    provider: str  # e2b | custom | none
    reason: str


def get_cloud_sandbox_status(settings: Settings) -> CloudSandboxStatus:
    if settings.e2b_api_key.strip():
        return CloudSandboxStatus(
            configured=True,
            provider="e2b",
            reason="E2B cloud sandbox configured (ephemeral Firecracker microVMs).",
        )
    if settings.cloud_sandbox_url.strip() and settings.cloud_sandbox_api_key.strip():
        try:
            validate_remote_provider_url(settings.cloud_sandbox_url, allow_loopback_http=True)
            return CloudSandboxStatus(
                configured=True,
                provider="custom",
                reason="Custom HTTPS cloud sandbox configured.",
            )
        except SecurityError as exc:
            return CloudSandboxStatus(configured=False, provider="custom", reason=str(exc))
    return CloudSandboxStatus(
        configured=False,
        provider="none",
        reason="No cloud sandbox key configured (set E2B_API_KEY or CLOUD_SANDBOX_URL + CLOUD_SANDBOX_API_KEY). Zero host shell fallback.",
    )


async def run_code_in_cloud_sandbox(
    language: str,
    code: str,
    settings: Settings,
    *,
    timeout_s: int = 20,
) -> dict[str, Any]:
    """
    Execute bounded code inside an isolated cloud sandbox (fail-closed if unconfigured).
    NEVER runs user or model code on the host/Vercel machine.
    """
    lang = language.lower().strip()
    if lang not in {"python", "javascript", "js"}:
        return {"status": "rejected", "stdout": "", "stderr": f"Unsupported language '{lang}'. Use python or javascript.", "exit_code": None}
    bounded_code = code[:16_000]
    st = get_cloud_sandbox_status(settings)
    if not st.configured:
        return {
            "status": "unavailable",
            "provider": st.provider,
            "stdout": "",
            "stderr": st.reason,
            "exit_code": None,
            "duration_ms": 0,
        }

    t0 = time.monotonic()
    bounded_timeout = max(3, min(45, timeout_s))
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(bounded_timeout + 5, connect=6.0),
            follow_redirects=False,
        ) as client:
            if st.provider == "custom":
                url = validate_remote_provider_url(settings.cloud_sandbox_url, allow_loopback_http=True)
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {settings.cloud_sandbox_api_key.strip()}"},
                    json={"language": "python" if lang == "python" else "javascript", "code": bounded_code, "timeout_s": bounded_timeout},
                )
            else:
                # E2B REST sandbox create -> fail clearly if plan/API shape differs
                resp = await client.post(
                    "https://api.e2b.dev/sandboxes",
                    headers={"X-API-Key": settings.e2b_api_key.strip()},
                    json={"templateID": "base", "timeout": bounded_timeout, "metadata": {"app": "nexora"}},
                )
                if resp.status_code >= 400:
                    raise RuntimeError(f"E2B returned HTTP {resp.status_code}: {redact_string(resp.text[:240])}")
                data = resp.json()
                sb_id = str(data.get("sandboxID") or data.get("sandboxId") or "").strip()
                return {
                    "status": "provisioned",
                    "provider": "e2b",
                    "sandbox_id": sb_id,
                    "stdout": "",
                    "stderr": "E2B sandbox provisioned; wire the E2B code-interpreter runtime URL to stream execution output.",
                    "exit_code": None,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                }

            dur = int((time.monotonic() - t0) * 1000)
            if resp.status_code >= 400:
                return {
                    "status": "error",
                    "provider": st.provider,
                    "stdout": "",
                    "stderr": f"Sandbox returned HTTP {resp.status_code}: {redact_string(resp.text[:240])}",
                    "exit_code": None,
                    "duration_ms": dur,
                }
            payload = resp.json()
            return {
                "status": "complete",
                "provider": st.provider,
                "stdout": str(payload.get("stdout", ""))[: settings.nexora_sandbox_max_output_bytes],
                "stderr": str(payload.get("stderr", ""))[: settings.nexora_sandbox_max_output_bytes],
                "exit_code": payload.get("exit_code"),
                "duration_ms": dur,
            }
    except Exception as exc:
        return {
            "status": "error",
            "provider": st.provider,
            "stdout": "",
            "stderr": redact_string(str(exc))[:300],
            "exit_code": None,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }
