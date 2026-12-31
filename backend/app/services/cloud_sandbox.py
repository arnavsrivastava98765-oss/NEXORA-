from __future__ import annotations

import json
import logging
import re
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
                # E2B code-interpreter REST lifecycle: create -> POST /execute -> always DELETE
                create_resp = await client.post(
                    "https://api.e2b.dev/sandboxes",
                    headers={"X-API-Key": settings.e2b_api_key.strip()},
                    json={
                        "templateID": "code-interpreter-v1",
                        "timeout": max(30, bounded_timeout + 15),
                        "metadata": {"app": "nexora"},
                    },
                )
                if create_resp.status_code >= 400:
                    raise RuntimeError(
                        f"E2B returned HTTP {create_resp.status_code}: {redact_string(create_resp.text[:240])}"
                    )
                data = create_resp.json()
                sb_id = str(data.get("sandboxID") or data.get("sandboxId") or "").strip()
                domain = str(data.get("domain") or "e2b.app").strip().lower()
                if not re.fullmatch(r"[A-Za-z0-9-]+", sb_id):
                    raise RuntimeError("E2B returned an invalid sandbox ID.")
                if domain not in {"e2b.app", "e2b.dev"}:
                    raise RuntimeError(f"Blocked unexpected E2B sandbox domain: {domain}")
                exec_headers: dict[str, str] = {"Content-Type": "application/json"}
                access_tok = str(data.get("envdAccessToken") or "").strip()
                if access_tok:
                    exec_headers["X-Access-Token"] = access_tok
                try:
                    exec_url = f"https://49999-{sb_id}.{domain}/execute"
                    exec_resp = await client.post(
                        exec_url,
                        headers=exec_headers,
                        json={
                            "code": bounded_code,
                            "language": "python" if lang == "python" else "javascript",
                        },
                    )
                    dur = int((time.monotonic() - t0) * 1000)
                    if exec_resp.status_code >= 400:
                        return {
                            "status": "error",
                            "provider": "e2b",
                            "sandbox_id": sb_id,
                            "stdout": "",
                            "stderr": f"E2B execute HTTP {exec_resp.status_code}: {redact_string(exec_resp.text[:240])}",
                            "exit_code": None,
                            "duration_ms": dur,
                        }
                    out_lines: list[str] = []
                    err_lines: list[str] = []
                    has_err = False
                    for line in exec_resp.text.splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except json.JSONDecodeError:
                            out_lines.append(line)
                            continue
                        etype = str(ev.get("type") or "").lower()
                        if etype == "stdout" and ev.get("text"):
                            out_lines.append(str(ev["text"]))
                        elif etype == "stderr" and ev.get("text"):
                            err_lines.append(str(ev["text"]))
                        elif etype == "error":
                            has_err = True
                            err_lines.append(
                                f"{ev.get('name', 'Error')}: {ev.get('value', '')}"
                            )
                        elif etype in {"result", "text"} and ev.get("text"):
                            out_lines.append(str(ev["text"]))
                    cap = settings.nexora_sandbox_max_output_bytes
                    return {
                        "status": "error" if has_err else "complete",
                        "provider": "e2b",
                        "sandbox_id": sb_id,
                        "stdout": "".join(out_lines)[:cap],
                        "stderr": "\n".join(err_lines)[:cap],
                        "exit_code": 1 if has_err else 0,
                        "duration_ms": dur,
                    }
                finally:
                    try:
                        await client.delete(
                            f"https://api.e2b.dev/sandboxes/{sb_id}",
                            headers={"X-API-Key": settings.e2b_api_key.strip()},
                        )
                    except Exception as del_exc:
                        logger.warning("Failed to delete E2B sandbox %s: %s", sb_id, type(del_exc).__name__)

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
