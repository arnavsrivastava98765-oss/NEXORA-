from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from app.core.config import Settings
from app.core.logging import redact_string
from app.core.secrets import _clean_secret_value, get_secret, get_secret_status
from app.core.security import SecurityError, validate_model_id, validate_remote_provider_url

logger = logging.getLogger(__name__)

ProviderId = Literal[
    "ollama",
    "nvidia",
    "openrouter",
    "groq",
    "cloudflare",
    "openai",
    "anthropic",
    "gemini",
    "gemini_cloud",
    "sarvam",
    "apinex",
    "deepseek",
    "custom_openai",
]


class ProviderError(Exception):
    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.status_code = status_code
        self.retryable = retryable


@dataclass
class ModelInfo:
    provider: ProviderId
    id: str
    display_name: str
    local: bool
    is_free: bool | None = None
    context_length: int | None = None
    supports_tools: bool | None = None
    supports_vision: bool | None = None
    input_price_per_m: float | None = None
    output_price_per_m: float | None = None
    capabilities_known: bool = False


@dataclass
class UsageInfo:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: float | None = None


@dataclass
class StreamChunk:
    delta: str = ""
    usage: UsageInfo | None = None
    done: bool = False
    error: str | None = None
    thinking: bool = False


@dataclass
class ProviderStatus:
    id: ProviderId
    label: str
    configured: bool
    local: bool
    hosted_disclosure_required: bool
    secret_source: str
    endpoint_host: str
    verification_status: str = "untested"  # untested | not_configured | reachable | error (only after real check)
    last_error: str | None = None
    supports_oauth_pkce: bool = False
    note: str = ""


@dataclass
class ChatPayload:
    model: str
    messages: list[dict[str, str]]
    system_prompt: str = ""
    temperature: float = 0.4
    max_tokens: int = 2048
    extra: dict[str, Any] = field(default_factory=dict)
    # Optional validated image attachments attached to the final user turn: [{mime_type, data_b64}]
    images: list[dict[str, str]] = field(default_factory=list)


def _safe_client(timeout_s: float, *, stream_read_s: float | None = None) -> httpx.AsyncClient:
    # Always disable automatic redirects to prevent SSRF/header-leak redirect hops
    read_t = stream_read_s if stream_read_s is not None else timeout_s
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_s, connect=min(6.0, timeout_s), read=read_t),
        follow_redirects=False,
    )


def _normalize_http_error(provider: str, status: int, body_text: str) -> ProviderError:
    snippet = redact_string(body_text[:280].replace("\n", " ").strip())
    retryable = status in {408, 429, 500, 502, 503, 504}
    if status == 401:
        msg = f"{provider} rejected authentication (HTTP 401). Check your API key."
    elif status == 403:
        msg = f"{provider} denied access (HTTP 403). Check key scopes or account tier."
    elif status == 404:
        msg = f"{provider} model or endpoint not found (HTTP 404)."
    elif status == 429:
        msg = f"{provider} rate limit reached (HTTP 429). Retry shortly or switch model."
    else:
        msg = f"{provider} returned HTTP {status}: {snippet}"
    return ProviderError(msg, provider=provider, status_code=status, retryable=retryable)


def parse_sse_lines(raw_line: str) -> tuple[str | None, str | None]:
    """Parse one SSE line into ('event'|'data', value)."""
    line = raw_line.strip()
    if not line or line.startswith(":"):
        return None, None
    if line.startswith("event:"):
        return "event", line[6:].strip()
    if line.startswith("data:"):
        return "data", line[5:].strip()
    return None, None


class ProviderAdapter:
    id: ProviderId
    label: str
    local: bool = False
    supports_oauth_pkce: bool = False

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def status(self) -> ProviderStatus:
        raise NotImplementedError

    async def list_models(self) -> list[ModelInfo]:
        raise NotImplementedError

    async def stream_chat(self, payload: ChatPayload) -> AsyncIterator[StreamChunk]:
        raise NotImplementedError
        yield StreamChunk()  # pragma: no cover

    async def _get_json_with_retry(
        self,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any] | list[Any]:
        last_err: Exception | None = None
        retries = 0 if self.local else self.settings.nexora_provider_max_retries
        req_timeout = 2.5 if self.local else min(20.0, self.settings.nexora_provider_timeout_seconds)
        for attempt in range(retries + 1):
            try:
                async with _safe_client(req_timeout) as client:
                    resp = await client.get(url, headers=headers or {})
                if resp.status_code >= 300 and resp.status_code < 400:
                    raise ProviderError(
                        f"{self.id} returned an unexpected redirect (HTTP {resp.status_code}); blocked for safety.",
                        provider=self.id,
                        status_code=resp.status_code,
                    )
                if resp.status_code >= 400:
                    raise _normalize_http_error(self.id, resp.status_code, resp.text)
                try:
                    return resp.json()
                except ValueError as exc:
                    raise ProviderError(
                        f"{self.label} returned invalid JSON.",
                        provider=self.id,
                        status_code=resp.status_code,
                    ) from exc
            except ProviderError as exc:
                last_err = exc
                if not exc.retryable or attempt >= retries:
                    raise
            except (httpx.ConnectError, httpx.TimeoutException) as exc:
                hint = (
                    f"{self.label} isn't installed or running at {url}. Paste a free NVIDIA NIM key in Settings (no download), or install Ollama."
                    if self.local
                    else f"Could not reach {self.label}: {type(exc).__name__}"
                )
                last_err = ProviderError(
                    hint,
                    provider=self.id,
                    retryable=not self.local,
                )
                if self.local or attempt >= retries:
                    raise last_err from exc
            await asyncio.sleep(0.4 * (2**attempt))
        raise last_err or ProviderError("Unknown provider failure", provider=self.id)


class OllamaAdapter(ProviderAdapter):
    id: ProviderId = "ollama"
    label = "Ollama (Local)"
    local = True

    def _base_url(self) -> str:
        return validate_remote_provider_url(
            self.settings.ollama_base_url,
            allow_loopback_http=True,
        )

    def _validate_policy(self) -> str:
        url = self._base_url()
        if not self.settings.ollama_allow_remote:
            from urllib.parse import urlparse

            host = (urlparse(url).hostname or "").lower()
            if host not in {"127.0.0.1", "localhost", "::1"}:
                raise SecurityError(
                    "Ollama is restricted to loopback by default. Set OLLAMA_ALLOW_REMOTE=true with HTTPS for remote hosts."
                )
        return url

    def status(self) -> ProviderStatus:
        try:
            url = self._validate_policy()
            from urllib.parse import urlparse

            host = (urlparse(url).hostname or "").lower()
            if self.settings.is_vercel and not self.settings.ollama_allow_remote and host in {"127.0.0.1", "localhost", "::1"}:
                return ProviderStatus(
                    id=self.id,
                    label=self.label,
                    configured=False,
                    local=True,
                    hosted_disclosure_required=False,
                    secret_source="none",
                    endpoint_host=url,
                    verification_status="not_configured",
                    note="Local-only runtime (unavailable on cloud deployments).",
                )
            return ProviderStatus(
                id=self.id,
                label=self.label,
                configured=True,
                local=True,
                hosted_disclosure_required=False,
                secret_source="none",
                endpoint_host=url,
                verification_status="untested",
                note="Local zero-key model runtime. Click Discover to verify if Ollama is running.",
            )
        except SecurityError as exc:
            return ProviderStatus(
                id=self.id,
                label=self.label,
                configured=False,
                local=True,
                hosted_disclosure_required=False,
                secret_source="none",
                endpoint_host=self.settings.ollama_base_url,
                verification_status="error",
                last_error=str(exc),
            )

    async def list_models(self) -> list[ModelInfo]:
        base = self._validate_policy()
        data = await self._get_json_with_retry(f"{base}/api/tags")
        models: list[ModelInfo] = []
        if isinstance(data, dict):
            for item in data.get("models", []):
                name = str(item.get("name", "")).strip()
                if not name:
                    continue
                models.append(
                    ModelInfo(
                        provider="ollama",
                        id=name,
                        display_name=name,
                        local=True,
                        is_free=True,
                        context_length=None,  # /api/tags does not report runtime context length reliably
                        supports_tools=None,
                        supports_vision=None,
                        input_price_per_m=0.0,
                        output_price_per_m=0.0,
                        capabilities_known=False,
                    )
                )
        return models

    async def stream_chat(self, payload: ChatPayload) -> AsyncIterator[StreamChunk]:
        base = self._validate_policy()
        msgs: list[dict[str, Any]] = []
        if payload.system_prompt:
            msgs.append({"role": "system", "content": payload.system_prompt})
        for idx, m in enumerate(payload.messages):
            if payload.images and idx == len(payload.messages) - 1 and m.get("role") == "user":
                parts: list[dict[str, Any]] = [{"type": "text", "text": m.get("content", "")}]
                for img in payload.images[:3]:
                    mime = img.get("mime_type", "image/png")
                    b64 = img.get("data_b64", "")
                    if b64:
                        parts.append(
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime};base64,{b64}"},
                            }
                        )
                msgs.append({"role": "user", "content": parts})
            else:
                msgs.append(m)

        body = {
            "model": payload.model,
            "messages": msgs,
            "stream": True,
            "options": {"temperature": payload.temperature},
        }
        try:
            async with _safe_client(self.settings.nexora_provider_timeout_seconds) as client:
                async with client.stream("POST", f"{base}/api/chat", json=body) as resp:
                    if 300 <= resp.status_code < 400:
                        raise ProviderError(
                            f"Ollama returned unexpected redirect (HTTP {resp.status_code}).",
                            provider=self.id,
                            status_code=resp.status_code,
                        )
                    if resp.status_code >= 400:
                        txt = (await resp.aread()).decode("utf-8", errors="replace")
                        raise _normalize_http_error(self.id, resp.status_code, txt)
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if obj.get("error"):
                            yield StreamChunk(error=str(obj["error"]), done=True)
                            return
                        delta = str((obj.get("message") or {}).get("content") or "")
                        if delta:
                            yield StreamChunk(delta=delta)
                        if obj.get("done"):
                            pt = obj.get("prompt_eval_count")
                            ct = obj.get("eval_count")
                            tt = (pt + ct) if isinstance(pt, int) and isinstance(ct, int) else None
                            yield StreamChunk(
                                done=True,
                                usage=UsageInfo(
                                    prompt_tokens=pt if isinstance(pt, int) else None,
                                    completion_tokens=ct if isinstance(ct, int) else None,
                                    total_tokens=tt,
                                    cost_usd=0.0,
                                ),
                            )
                            return
                    yield StreamChunk(error="Ollama stream ended unexpectedly before completion.", done=True)
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise ProviderError(
                f"Cannot reach local Ollama at {base}. Install/start Ollama to run local models.",
                provider=self.id,
                retryable=True,
            ) from exc


class OpenAICompatibleBaseAdapter(ProviderAdapter):
    """Shared SSE streaming & chat adapter for OpenAI, OpenRouter, and custom OpenAI-compatible APIs."""

    secret_slot: str = "openai"
    allow_loopback_http: bool = False

    def _base_url(self) -> str:
        raise NotImplementedError

    def _extra_headers(self) -> dict[str, str]:
        return {}

    def status(self) -> ProviderStatus:
        st = get_secret_status(self.secret_slot, self.settings)
        try:
            url = self._base_url()
            configured = bool(url and st.configured)
            err = None
        except SecurityError as exc:
            url = ""
            configured = False
            err = str(exc)
        return ProviderStatus(
            id=self.id,
            label=self.label,
            configured=configured,
            local=self.local,
            hosted_disclosure_required=not self.local,
            secret_source=st.source,
            endpoint_host=url or "(not set)",
            verification_status="error" if err else ("untested" if configured else "not_configured"),
            last_error=err,
            supports_oauth_pkce=self.supports_oauth_pkce,
        )

    def _auth_headers(self) -> dict[str, str]:
        key, _ = get_secret(self.secret_slot, self.settings)
        if not key:
            raise ProviderError(
                f"{self.label} is not configured. Add its API key via Settings (OS Credential Manager) or .env.",
                provider=self.id,
            )
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "NEXORA-FRIDAY/1.0",
        }
        headers.update(self._extra_headers())
        return headers

    def _parse_model_item(self, item: dict[str, Any]) -> ModelInfo | None:
        mid = str(item.get("id", "")).strip()
        if not mid:
            return None
        ctx = item.get("context_length")
        ctx_int = int(ctx) if isinstance(ctx, int | float) and ctx > 0 else None
        is_free: bool | None = None
        in_price: float | None = None
        out_price: float | None = None
        pricing = item.get("pricing")
        if isinstance(pricing, dict):
            try:
                p_in = float(pricing["prompt"])
                p_out = float(pricing["completion"])
                in_price = round(p_in * 1_000_000, 4)
                out_price = round(p_out * 1_000_000, 4)
                is_free = (p_in == 0.0 and p_out == 0.0)
            except (KeyError, TypeError, ValueError):
                pass
        if is_free is None and mid.endswith(":free"):
            is_free = True
        supported = item.get("supported_parameters")
        tools: bool | None = None
        if isinstance(supported, list):
            tools = "tools" in supported or "tool_choice" in supported
        arch = item.get("architecture")
        vision: bool | None = None
        if isinstance(arch, dict):
            modality = str(arch.get("modality", "")).lower()
            if modality:
                vision = "image" in modality
        return ModelInfo(
            provider=self.id,
            id=mid,
            display_name=str(item.get("name") or mid),
            local=self.local,
            is_free=is_free,
            context_length=ctx_int,
            supports_tools=tools,
            supports_vision=vision,
            input_price_per_m=in_price,
            output_price_per_m=out_price,
            capabilities_known=(ctx_int is not None or tools is not None or vision is not None),
        )

    async def list_models(self) -> list[ModelInfo]:
        base = self._base_url()
        headers = self._auth_headers()
        data = await self._get_json_with_retry(f"{base}/models", headers=headers)
        items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        out: list[ModelInfo] = []
        for item in items:
            if isinstance(item, dict):
                parsed = self._parse_model_item(item)
                if parsed:
                    out.append(parsed)
        return out

    def _extra_body(self, payload: ChatPayload) -> dict[str, Any]:
        return {}

    def _prepare_body(self, body: dict[str, Any], payload: ChatPayload) -> dict[str, Any]:
        return body

    def _stream_read_timeout(self, payload: ChatPayload) -> float:
        return 12.0

    async def stream_chat(self, payload: ChatPayload) -> AsyncIterator[StreamChunk]:
        base = self._base_url()
        headers = self._auth_headers()
        headers["Accept"] = "text/event-stream"
        msgs: list[dict[str, Any]] = []
        if payload.system_prompt:
            msgs.append({"role": "system", "content": payload.system_prompt})
        for idx, m in enumerate(payload.messages):
            if payload.images and idx == len(payload.messages) - 1 and m.get("role") == "user":
                parts: list[dict[str, Any]] = [{"type": "text", "text": m.get("content", "")}]
                for img in payload.images[:3]:
                    mime = img.get("mime_type", "image/png")
                    b64 = img.get("data_b64", "")
                    if b64:
                        parts.append(
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime};base64,{b64}"},
                            }
                        )
                msgs.append({"role": "user", "content": parts})
            else:
                msgs.append(m)

        body: dict[str, Any] = {
            "model": payload.model,
            "messages": msgs,
            "stream": True,
            "temperature": payload.temperature,
            "max_tokens": payload.max_tokens,
        }
        body.update(self._extra_body(payload))
        if self.id in {"openai", "openrouter"}:
            body["stream_options"] = {"include_usage": True}
        body = self._prepare_body(body, payload)

        usage = UsageInfo()
        emitted_content = False
        emitted_thinking = False
        try:
            read_t = self._stream_read_timeout(payload)
            async with _safe_client(self.settings.nexora_provider_timeout_seconds, stream_read_s=read_t) as client:
                async with client.stream("POST", f"{base}/chat/completions", headers=headers, json=body) as resp:
                    if 300 <= resp.status_code < 400:
                        raise ProviderError(
                            f"{self.label} returned unexpected redirect (HTTP {resp.status_code}).",
                            provider=self.id,
                            status_code=resp.status_code,
                        )
                    if resp.status_code >= 400:
                        txt = (await resp.aread()).decode("utf-8", errors="replace")
                        raise _normalize_http_error(self.id, resp.status_code, txt)
                    async for raw_line in resp.aiter_lines():
                        kind, val = parse_sse_lines(raw_line)
                        if kind != "data" or not val:
                            continue
                        if val == "[DONE]":
                            if not emitted_content:
                                yield StreamChunk(
                                    error=f"{self.label} returned no answer text (model may have exhausted max_tokens reasoning).",
                                    done=True,
                                )
                                return
                            yield StreamChunk(done=True, usage=usage if usage.total_tokens is not None or usage.prompt_tokens is not None else None)
                            return
                        try:
                            obj = json.loads(val)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(obj.get("usage"), dict):
                            u = obj["usage"]
                            usage.prompt_tokens = u.get("prompt_tokens")
                            usage.completion_tokens = u.get("completion_tokens")
                            usage.total_tokens = u.get("total_tokens")
                            cost = u.get("cost")
                            if isinstance(cost, int | float):
                                usage.cost_usd = float(cost)
                        choices = obj.get("choices") or []
                        if choices:
                            delta_obj = choices[0].get("delta") or {}
                            content = delta_obj.get("content")
                            if isinstance(content, str) and content:
                                emitted_content = True
                                yield StreamChunk(delta=content)
                            elif not emitted_content and not emitted_thinking and delta_obj.get("reasoning_content"):
                                emitted_thinking = True
                                yield StreamChunk(thinking=True)
            if not emitted_content:
                yield StreamChunk(
                    error=f"{self.label} stream ended with empty response.",
                    done=True,
                )
                return
            yield StreamChunk(done=True, usage=usage if usage.total_tokens is not None or usage.prompt_tokens is not None else None)
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise ProviderError(
                f"Network error contacting {self.label}: {type(exc).__name__}",
                provider=self.id,
                retryable=True,
            ) from exc


_NON_CHAT_TOKENS = (
    "embed",
    "rerank",
    "bge-",
    "reward",
    "nv-parse",
    "nemoretriever",
    "clip",
    "deplot",
    "whisper",
    "orpheus",
    "tts",
    "-asr",
    "parakeet",
    "canary-",
    "guard",
    "safety-",
    "vila",
    "fuyu",
    "kosmos",
    "paligemma",
    "gliner",
    "-pii",
    "starcoder2",
    "video-detector",
    "synthetic-video",
    "calibration",
    "riva-translate",
    "-translate-",
    "pplx-decider",
    "decision-8b",
)


def _is_chat_candidate_id(model_id: str) -> bool:
    low = model_id.lower()
    return not any(tok in low for tok in _NON_CHAT_TOKENS)


class NvidiaNimAdapter(OpenAICompatibleBaseAdapter):
    id: ProviderId = "nvidia"
    label = "NVIDIA NIM"
    secret_slot = "nvidia"

    def _base_url(self) -> str:
        return validate_remote_provider_url(self.settings.nvidia_base_url, allow_loopback_http=False)

    def status(self) -> ProviderStatus:
        st = super().status()
        st.note = "1 free key unlocks Llama, DeepSeek, Mistral, Gemma & Nemotron (prototyping tier, up to ~40 RPM)."
        return st

    def _extra_body(self, payload: ChatPayload) -> dict[str, Any]:
        # Disable hidden chain-of-thought on fast interactive CHAT/probe turns for reasoning families
        if payload.extra.get("fast_chat"):
            low = payload.model.lower()
            if low.startswith(
                ("qwen/", "nvidia/nemotron-", "thinkingmachines/", "z-ai/", "stepfun-ai/", "minimaxai/", "moonshotai/")
            ):
                return {"chat_template_kwargs": {"enable_thinking": False}}
        return {}

    def _stream_read_timeout(self, payload: ChatPayload) -> float:
        ov = payload.extra.get("read_timeout_s")
        if isinstance(ov, (int, float)):
            return max(5.0, min(55.0, float(ov)))
        return 25.0

    async def list_models(self) -> list[ModelInfo]:
        models = await super().list_models()
        chat_models = [m for m in models if _is_chat_candidate_id(m.id)]
        for m in chat_models:
            # NVIDIA build.nvidia.com developer keys run on the free prototyping rate-limit tier
            if m.is_free is None:
                m.is_free = True
        return chat_models


class GroqAdapter(OpenAICompatibleBaseAdapter):
    id: ProviderId = "groq"
    label = "GroqCloud"
    secret_slot = "groq"

    def _base_url(self) -> str:
        return validate_remote_provider_url(self.settings.groq_base_url, allow_loopback_http=False)

    def _grok_env_for_groq(self) -> str:
        import os as _os

        for env_name in ("GROK_API_KEY", "GROK_KEY", "GROK_APIKEY___"):
            raw = _clean_secret_value(_os.environ.get(env_name, ""))
            if raw.startswith("gsk_"):
                return raw
        return ""

    def _prepare_body(self, body: dict[str, Any], payload: ChatPayload) -> dict[str, Any]:
        # Groq recommends max_completion_tokens over deprecated max_tokens, and reasoning models need headroom.
        max_tok = int(body.pop("max_tokens", payload.max_tokens) or payload.max_tokens or 2048)
        low = payload.model.lower()
        if any(tok in low for tok in ("gpt-oss", "qwen3", "deepseek-r1", "r1-distill")):
            max_tok = max(max_tok, 2048)
        body["max_completion_tokens"] = max_tok
        return body

    def _stream_read_timeout(self, payload: ChatPayload) -> float:
        return 25.0

    def _auth_headers(self) -> dict[str, str]:
        key, _ = get_secret(self.secret_slot, self.settings)
        if not key:
            key = self._grok_env_for_groq()
        if not key:
            raise ProviderError(
                f"{self.label} is not configured. Add GROQ_API_KEY in Settings or env.",
                provider=self.id,
            )
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "NEXORA-FRIDAY/1.0",
        }

    def status(self) -> ProviderStatus:
        st = super().status()
        if not st.configured and self._grok_env_for_groq():
            st.configured = True
            st.secret_source = "env"
            st.verification_status = "untested"
            st.note = "Detected gsk_ key in GROK_API_KEY (auto-routed to GroqCloud)."
        else:
            st.note = "Free fast OpenAI-compatible tier (no credit card; model limits vary)."
        return st

    async def list_models(self) -> list[ModelInfo]:
        models = await super().list_models()
        return [m for m in models if _is_chat_candidate_id(m.id)]


class CloudflareWorkersAIAdapter(OpenAICompatibleBaseAdapter):
    id: ProviderId = "cloudflare"
    label = "Cloudflare Workers AI"
    secret_slot = "cloudflare"

    def __init__(self, settings: Settings, account_id: str = "") -> None:
        import os as _os

        super().__init__(settings)
        env_aid = ""
        for k in ("CLOUDFLARE_ACCOUNT_ID", "CF_ACCOUNT_ID", "CLOUDFLARE_ID"):
            v = _clean_secret_value(_os.environ.get(k, ""))
            if v:
                env_aid = v
                break
        if not env_aid:
            for raw_k, raw_v in _os.environ.items():
                ku = raw_k.upper()
                if (("CLOUDFLARE" in ku or "CF_" in ku) and ("ACCOUNT" in ku or ku.endswith("_ID"))):
                    cleaned = _clean_secret_value(raw_v)
                    if cleaned and len(cleaned) >= 16:
                        env_aid = cleaned
                        break
        self._account_id = (account_id or settings.cloudflare_account_id or env_aid).strip()

    def _base_url(self) -> str:
        import re as _re

        aid = self._account_id
        if not aid:
            raise SecurityError("Cloudflare Account ID is not configured.")
        if not _re.fullmatch(r"[A-Za-z0-9]{16,64}", aid):
            raise SecurityError("Invalid Cloudflare Account ID format.")
        return validate_remote_provider_url(
            f"https://api.cloudflare.com/client/v4/accounts/{aid}/ai/v1",
            allow_loopback_http=False,
        )

    def status(self) -> ProviderStatus:
        key_st = get_secret_status(self.secret_slot, self.settings)
        if not self._account_id:
            note = (
                "Cloudflare token IS set — just add CLOUDFLARE_ACCOUNT_ID (from dash.cloudflare.com) and Redeploy/Save."
                if key_st.configured
                else "10,000 free Neurons/day (no credit card). Set Account ID + API token in Settings."
            )
            return ProviderStatus(
                id=self.id,
                label=self.label,
                configured=False,
                local=False,
                hosted_disclosure_required=True,
                secret_source=key_st.source,
                endpoint_host="(Account ID not set)",
                verification_status="not_configured",
                note=note,
            )
        st = super().status()
        st.note = "10,000 free Neurons/day (no credit card)."
        return st

    def _stream_read_timeout(self, payload: ChatPayload) -> float:
        return 25.0

    async def list_models(self) -> list[ModelInfo]:
        # Cloudflare's OpenAI compat /ai/v1/models returns 405; use native catalog endpoint instead.
        import re as _re

        aid = self._account_id
        if not aid or not _re.fullmatch(r"[A-Za-z0-9]{16,64}", aid):
            raise SecurityError("Invalid or missing Cloudflare Account ID.")
        headers = self._auth_headers()
        search_url = (
            f"https://api.cloudflare.com/client/v4/accounts/{aid}"
            "/ai/models/search?task=Text%20Generation&per_page=50"
        )
        try:
            data = await self._get_json_with_retry(search_url, headers=headers)
            items = data.get("result", []) if isinstance(data, dict) else []
            out: list[ModelInfo] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get("name") or "").strip()
                if not mid or not _is_chat_candidate_id(mid):
                    continue
                out.append(
                    ModelInfo(
                        provider="cloudflare",
                        id=mid,
                        display_name=mid.split("/")[-1],
                        local=False,
                        is_free=True,
                        capabilities_known=True,
                    )
                )
            if out:
                return out
        except ProviderError as exc:
            if exc.status_code not in {403, 404, 405}:
                raise
        return [
            ModelInfo(
                provider="cloudflare",
                id="@cf/meta/llama-3.3-70b-instruct-fp8-fast",
                display_name="llama-3.3-70b-instruct-fp8-fast",
                local=False,
                is_free=True,
                capabilities_known=True,
            ),
            ModelInfo(
                provider="cloudflare",
                id="@cf/meta/llama-3.1-8b-instruct-fast",
                display_name="llama-3.1-8b-instruct-fast",
                local=False,
                is_free=True,
                capabilities_known=True,
            ),
            ModelInfo(
                provider="cloudflare",
                id="@cf/qwen/qwen2.5-coder-32b-instruct",
                display_name="qwen2.5-coder-32b-instruct",
                local=False,
                is_free=True,
                capabilities_known=True,
            ),
        ]


class OpenRouterAdapter(OpenAICompatibleBaseAdapter):
    id: ProviderId = "openrouter"
    label = "OpenRouter"
    secret_slot = "openrouter"
    supports_oauth_pkce = True

    def _base_url(self) -> str:
        return validate_remote_provider_url(self.settings.openrouter_base_url, allow_loopback_http=False)

    def _extra_headers(self) -> dict[str, str]:
        return {
            "X-Title": self.settings.openrouter_app_name,
            "HTTP-Referer": self.settings.openrouter_site_url,
        }

    def status(self) -> ProviderStatus:
        st = super().status()
        st.note = "Supports 1-click official OAuth PKCE login or API key (unlocks :free and frontier models)."
        return st


class OpenAIAdapter(OpenAICompatibleBaseAdapter):
    id: ProviderId = "openai"
    label = "OpenAI"
    secret_slot = "openai"

    def _base_url(self) -> str:
        return validate_remote_provider_url(self.settings.openai_base_url, allow_loopback_http=False)

    def _is_modern_reasoning_model(self, model_id: str) -> bool:
        import re as _re

        low = model_id.lower()
        return bool(_re.search(r"^(?:gpt-[5-9]|o[1-9](?:-|$))", low))

    def _prepare_body(self, body: dict[str, Any], payload: ChatPayload) -> dict[str, Any]:
        # GPT-5/6+ and o-series reject max_tokens (require max_completion_tokens) and custom temperature
        if self._is_modern_reasoning_model(payload.model):
            tok = body.pop("max_tokens", None)
            if tok is not None:
                body["max_completion_tokens"] = max(int(tok), 2048)
            body.pop("temperature", None)
        return body

    def _stream_read_timeout(self, payload: ChatPayload) -> float:
        return 25.0 if self._is_modern_reasoning_model(payload.model) else 12.0


class CustomOpenAIAdapter(OpenAICompatibleBaseAdapter):
    id: ProviderId = "custom_openai"
    secret_slot = "custom_openai"

    def __init__(self, settings: Settings, base_url_override: str = "", label_override: str = "") -> None:
        super().__init__(settings)
        self._url_override = base_url_override.strip()
        self._label_override = label_override.strip()

    def _xai_fallback_key(self) -> str:
        import os as _os

        for env_name in ("XAI_API_KEY", "XAI_KEY"):
            direct = _os.environ.get(env_name, "").strip()
            if direct:
                return direct
        # Accept non-gsk_ keys saved under GROK_API_KEY / GROK_KEY (gsk_ routes to GroqCloud)
        for env_name in ("GROK_API_KEY", "GROK_KEY", "GROK_APIKEY___"):
            grok_env = _clean_secret_value(_os.environ.get(env_name, ""))
            if grok_env and not grok_env.startswith("gsk_"):
                return grok_env
        return ""

    @property
    def label(self) -> str:  # type: ignore[override]
        if self._label_override:
            return self._label_override
        if self.settings.custom_openai_name and self.settings.custom_openai_name != "Custom OpenAI-Compatible":
            return self.settings.custom_openai_name
        if not self._raw_explicit_url() and self._xai_fallback_key():
            return "xAI Grok"
        return self.settings.custom_openai_name or "Custom OpenAI-Compatible"

    def _raw_explicit_url(self) -> str:
        return self._url_override or self.settings.custom_openai_base_url.strip()

    def _raw_url(self) -> str:
        explicit = self._raw_explicit_url()
        if explicit:
            return explicit
        if self._xai_fallback_key():
            return "https://api.x.ai/v1"
        return ""

    def _auth_headers(self) -> dict[str, str]:
        key, _ = get_secret(self.secret_slot, self.settings)
        if not key:
            key = self._xai_fallback_key()
        if not key:
            raise ProviderError(
                f"{self.label} is not configured. Set CUSTOM_OPENAI_API_KEY + CUSTOM_OPENAI_BASE_URL (or XAI_API_KEY) in Settings or env.",
                provider=self.id,
            )
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "NEXORA-FRIDAY/1.0",
        }

    def _base_url(self) -> str:
        raw = self._raw_url()
        if not raw:
            raise SecurityError("Custom OpenAI-Compatible Base URL is not configured.")
        return validate_remote_provider_url(
            raw,
            allow_loopback_http=self.settings.custom_openai_allow_loopback_http,
        )

    def status(self) -> ProviderStatus:
        import os as _os

        key_st = get_secret_status(self.secret_slot, self.settings)
        has_xai = bool(self._xai_fallback_key())
        has_grok_typo = bool(_os.environ.get("GROK_API_KEY", "").strip())
        if not self._raw_url():
            note = "Enter any HTTPS OpenAI-compatible Base URL + API key (or set XAI_API_KEY in Vercel env)."
            if key_st.configured:
                note = "API key IS set — just set CUSTOM_OPENAI_BASE_URL (e.g. https://api.x.ai/v1) and Save/Redeploy."
            elif has_grok_typo:
                note = "Detected GROK_API_KEY in env — rename it to XAI_API_KEY (if xai-...) or GROQ_API_KEY (if gsk_...), then Redeploy."
            return ProviderStatus(
                id=self.id,
                label=self.label,
                configured=False,
                local=False,
                hosted_disclosure_required=True,
                secret_source=key_st.source,
                endpoint_host="(not set)",
                verification_status="not_configured",
                note=note,
            )
        if not key_st.configured and has_xai:
            return ProviderStatus(
                id=self.id,
                label=self.label,
                configured=True,
                local=False,
                hosted_disclosure_required=True,
                secret_source="env",
                endpoint_host=self._raw_url(),
                verification_status="untested",
                note="Detected xAI Grok key in env (https://api.x.ai/v1).",
            )
        st = super().status()
        from urllib.parse import urlparse

        host = (urlparse(st.endpoint_host).hostname or "").lower()
        if host in {"127.0.0.1", "localhost", "::1"}:
            st.local = True
            st.hosted_disclosure_required = False
        return st


class AnthropicAdapter(ProviderAdapter):
    id: ProviderId = "anthropic"
    label = "Anthropic"
    local = False

    def _base_url(self) -> str:
        return validate_remote_provider_url(self.settings.anthropic_base_url, allow_loopback_http=False)

    def _headers(self) -> dict[str, str]:
        key, _ = get_secret("anthropic", self.settings)
        if not key:
            raise ProviderError(
                "Anthropic is not configured. Add ANTHROPIC_API_KEY via Settings or .env.",
                provider=self.id,
            )
        return {
            "x-api-key": key,
            "anthropic-version": self.settings.anthropic_api_version,
            "content-type": "application/json",
            "accept": "text/event-stream",
        }

    def status(self) -> ProviderStatus:
        st = get_secret_status("anthropic", self.settings)
        try:
            url = self._base_url()
            err = None
        except SecurityError as exc:
            url = self.settings.anthropic_base_url
            err = str(exc)
        return ProviderStatus(
            id=self.id,
            label=self.label,
            configured=bool(st.configured and not err),
            local=False,
            hosted_disclosure_required=True,
            secret_source=st.source,
            endpoint_host=url,
            verification_status="error" if err else ("untested" if st.configured else "not_configured"),
            last_error=err,
        )

    async def list_models(self) -> list[ModelInfo]:
        base = self._base_url()
        headers = self._headers()
        data = await self._get_json_with_retry(f"{base}/v1/models", headers=headers)
        out: list[ModelInfo] = []
        if isinstance(data, dict):
            for item in data.get("data", []):
                mid = str(item.get("id", "")).strip()
                if mid:
                    out.append(
                        ModelInfo(
                            provider="anthropic",
                            id=mid,
                            display_name=str(item.get("display_name") or mid),
                            local=False,
                            is_free=False,
                            capabilities_known=False,
                        )
                    )
        return out

    async def stream_chat(self, payload: ChatPayload) -> AsyncIterator[StreamChunk]:
        base = self._base_url()
        headers = self._headers()
        anth_msgs: list[dict[str, Any]] = []
        raw_filtered = [m for m in payload.messages if m.get("role") in {"user", "assistant"}]
        for idx, m in enumerate(raw_filtered):
            if payload.images and idx == len(raw_filtered) - 1 and m.get("role") == "user":
                blocks: list[dict[str, Any]] = []
                for img in payload.images[:3]:
                    b64 = img.get("data_b64", "")
                    if b64:
                        blocks.append(
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": img.get("mime_type", "image/png"),
                                    "data": b64,
                                },
                            }
                        )
                blocks.append({"type": "text", "text": m.get("content", "")})
                anth_msgs.append({"role": "user", "content": blocks})
            else:
                anth_msgs.append(m)
        body: dict[str, Any] = {
            "model": payload.model,
            "max_tokens": payload.max_tokens,
            "temperature": payload.temperature,
            "stream": True,
            "messages": anth_msgs,
        }
        if payload.system_prompt:
            body["system"] = payload.system_prompt

        usage = UsageInfo()
        try:
            async with _safe_client(self.settings.nexora_provider_timeout_seconds) as client:
                async with client.stream("POST", f"{base}/v1/messages", headers=headers, json=body) as resp:
                    if 300 <= resp.status_code < 400:
                        raise ProviderError(
                            f"Anthropic returned unexpected redirect (HTTP {resp.status_code}).",
                            provider=self.id,
                            status_code=resp.status_code,
                        )
                    if resp.status_code >= 400:
                        txt = (await resp.aread()).decode("utf-8", errors="replace")
                        raise _normalize_http_error(self.id, resp.status_code, txt)
                    async for raw_line in resp.aiter_lines():
                        kind, val = parse_sse_lines(raw_line)
                        if kind != "data" or not val:
                            continue
                        try:
                            obj = json.loads(val)
                        except json.JSONDecodeError:
                            continue
                        etype = obj.get("type")
                        if etype == "message_start":
                            u = (obj.get("message") or {}).get("usage") or {}
                            if isinstance(u.get("input_tokens"), int):
                                usage.prompt_tokens = u["input_tokens"]
                        elif etype == "content_block_delta":
                            delta = obj.get("delta") or {}
                            if delta.get("type") == "text_delta" and delta.get("text"):
                                yield StreamChunk(delta=str(delta["text"]))
                        elif etype == "message_delta":
                            u = obj.get("usage") or {}
                            if isinstance(u.get("output_tokens"), int):
                                usage.completion_tokens = u["output_tokens"]
                        elif etype == "message_stop":
                            if usage.prompt_tokens is not None and usage.completion_tokens is not None:
                                usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
                            yield StreamChunk(
                                done=True,
                                usage=usage if (usage.prompt_tokens is not None or usage.completion_tokens is not None) else None,
                            )
                            return
                        elif etype == "error":
                            err_msg = redact_string(str((obj.get("error") or {}).get("message") or "Anthropic stream error"))
                            yield StreamChunk(error=err_msg, done=True)
                            return
                    yield StreamChunk(error="Anthropic stream ended unexpectedly before completion.", done=True)
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise ProviderError(
                f"Network error contacting Anthropic: {type(exc).__name__}",
                provider=self.id,
                retryable=True,
            ) from exc


class GeminiAdapter(ProviderAdapter):
    id: ProviderId = "gemini"
    label = "Google Gemini"
    local = False

    def _base_url(self) -> str:
        return validate_remote_provider_url(self.settings.gemini_base_url, allow_loopback_http=False)

    def _headers(self) -> dict[str, str]:
        key, _ = get_secret("gemini", self.settings)
        if not key:
            raise ProviderError(
                "Gemini is not configured. Add GEMINI_API_KEY via Settings or .env.",
                provider=self.id,
            )
        # Send API key in header (never query param) to prevent leakage in proxy/access logs
        return {"x-goog-api-key": key, "Content-Type": "application/json"}

    def status(self) -> ProviderStatus:
        st = get_secret_status("gemini", self.settings)
        try:
            url = self._base_url()
            err = None
        except SecurityError as exc:
            url = self.settings.gemini_base_url
            err = str(exc)
        return ProviderStatus(
            id=self.id,
            label=self.label,
            configured=bool(st.configured and not err),
            local=False,
            hosted_disclosure_required=True,
            secret_source=st.source,
            endpoint_host=url,
            verification_status="error" if err else ("untested" if st.configured else "not_configured"),
            last_error=err,
        )

    async def list_models(self) -> list[ModelInfo]:
        base = self._base_url()
        headers = self._headers()
        data = await self._get_json_with_retry(f"{base}/models", headers=headers)
        out: list[ModelInfo] = []
        if isinstance(data, dict):
            for item in data.get("models", []):
                methods = item.get("supportedGenerationMethods") or []
                if "generateContent" not in methods:
                    continue
                raw_name = str(item.get("name", ""))
                mid = raw_name.removeprefix("models/")
                if not mid:
                    continue
                ctx = item.get("inputTokenLimit")
                out.append(
                    ModelInfo(
                        provider="gemini",
                        id=mid,
                        display_name=str(item.get("displayName") or mid),
                        local=False,
                        context_length=int(ctx) if isinstance(ctx, int) else None,
                        capabilities_known=isinstance(ctx, int),
                    )
                )
        return out

    async def stream_chat(self, payload: ChatPayload) -> AsyncIterator[StreamChunk]:
        base = self._base_url()
        headers = self._headers()
        raw_filtered = [m for m in payload.messages if m.get("role") in {"user", "assistant"}]
        contents: list[dict[str, Any]] = []
        for idx, m in enumerate(raw_filtered):
            parts: list[dict[str, Any]] = [{"text": m.get("content", "")}]
            if payload.images and idx == len(raw_filtered) - 1 and m.get("role") == "user":
                for img in payload.images[:3]:
                    b64 = img.get("data_b64", "")
                    if b64:
                        parts.append(
                            {
                                "inlineData": {
                                    "mimeType": img.get("mime_type", "image/png"),
                                    "data": b64,
                                }
                            }
                        )
            contents.append(
                {
                    "role": "model" if m.get("role") == "assistant" else "user",
                    "parts": parts,
                }
            )
        low_m = payload.model.lower()
        no_sys_inst = "antigravity" in low_m or low_m.startswith("gemma-")
        is_heavy_gemini = any(
            t in low_m for t in ("gemini-4", "gemini-3", "-pro", "gemma-4", "flash-latest")
        )
        gen_cfg: dict[str, Any] = {
            "maxOutputTokens": max(payload.max_tokens, 4096) if is_heavy_gemini else payload.max_tokens,
        }
        if not is_heavy_gemini:
            gen_cfg["temperature"] = payload.temperature
        if payload.system_prompt and no_sys_inst and contents:
            # Models like antigravity-preview & Gemma reject developer/systemInstruction field
            contents[0]["parts"].insert(0, {"text": f"[Instructions]\n{payload.system_prompt}\n\n"})
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        if payload.system_prompt and not no_sys_inst:
            body["systemInstruction"] = {"parts": [{"text": payload.system_prompt}]}

        safe_model = validate_model_id(payload.model, gemini=True)
        url = f"{base}/models/{safe_model}:streamGenerateContent?alt=sse"
        usage = UsageInfo()
        emitted_text = False
        emitted_thinking = False
        try:
            ov_t = payload.extra.get("read_timeout_s")
            read_t = (
                max(5.0, min(55.0, float(ov_t)))
                if isinstance(ov_t, (int, float))
                else (30.0 if is_heavy_gemini else 15.0)
            )
            async with _safe_client(max(self.settings.nexora_provider_timeout_seconds, read_t + 5.0), stream_read_s=read_t) as client:
                async with client.stream("POST", url, headers=headers, json=body) as resp:
                    if 300 <= resp.status_code < 400:
                        raise ProviderError(
                            f"Gemini returned unexpected redirect (HTTP {resp.status_code}).",
                            provider=self.id,
                            status_code=resp.status_code,
                        )
                    if resp.status_code >= 400:
                        txt = (await resp.aread()).decode("utf-8", errors="replace")
                        raise _normalize_http_error(self.id, resp.status_code, txt)
                    async for raw_line in resp.aiter_lines():
                        kind, val = parse_sse_lines(raw_line)
                        if kind != "data" or not val:
                            continue
                        try:
                            obj = json.loads(val)
                        except json.JSONDecodeError:
                            continue
                        um = obj.get("usageMetadata")
                        if isinstance(um, dict):
                            usage.prompt_tokens = um.get("promptTokenCount")
                            usage.completion_tokens = um.get("candidatesTokenCount")
                            usage.total_tokens = um.get("totalTokenCount")
                        cands = obj.get("candidates") or []
                        if cands:
                            parts = ((cands[0].get("content") or {}).get("parts")) or []
                            for p in parts:
                                if p.get("thought") is True:
                                    if not emitted_text and not emitted_thinking:
                                        emitted_thinking = True
                                        yield StreamChunk(thinking=True)
                                    continue
                                t = p.get("text")
                                if isinstance(t, str) and t:
                                    emitted_text = True
                                    yield StreamChunk(delta=t)
            if not emitted_text:
                yield StreamChunk(
                    error="Gemini stream ended with empty response.",
                    done=True,
                )
                return
            yield StreamChunk(done=True, usage=usage if (usage.prompt_tokens is not None or usage.total_tokens is not None) else None)
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise ProviderError(
                f"Network error contacting Gemini: {type(exc).__name__}",
                provider=self.id,
                retryable=True,
            ) from exc


class SarvamAdapter(OpenAICompatibleBaseAdapter):
    """First-class Sarvam AI adapter (api.sarvam.ai/v2, native api-subscription-key + Bearer)."""

    id: ProviderId = "sarvam"
    label = "Sarvam AI"
    secret_slot = "sarvam"

    def _base_url(self) -> str:
        return validate_remote_provider_url(self.settings.sarvam_base_url, allow_loopback_http=False)

    def _extra_headers(self) -> dict[str, str]:
        key, _ = get_secret(self.secret_slot, self.settings)
        return {"api-subscription-key": key} if key else {}

    def status(self) -> ProviderStatus:
        st = super().status()
        st.note = "India's flagship Sarvam AI (sarvam-105b · English, Hinglish & Indian languages)."
        return st

    def _stream_read_timeout(self, payload: ChatPayload) -> float:
        return 25.0

    async def list_models(self) -> list[ModelInfo]:
        try:
            models = await super().list_models()
            if models:
                return models
        except ProviderError as exc:
            if exc.status_code not in {404, 405, 501}:
                raise
        # Official Sarvam AI /v2/chat/completions catalog when /models endpoint isn't exposed
        return [
            ModelInfo(
                provider="sarvam",
                id="sarvam-105b",
                display_name="sarvam-105b",
                local=False,
                context_length=128_000,
                capabilities_known=True,
            ),
            ModelInfo(
                provider="sarvam",
                id="sarvam-105b-conversations",
                display_name="sarvam-105b-conversations",
                local=False,
                context_length=128_000,
                capabilities_known=True,
            ),
        ]


class ApinexAdapter(OpenAICompatibleBaseAdapter):
    """First-class APInex OpenAI-compatible gateway adapter (api.apinex.bond/v1)."""

    id: ProviderId = "apinex"
    label = "APInex"
    secret_slot = "apinex"

    def _base_url(self) -> str:
        return validate_remote_provider_url(self.settings.apinex_base_url, allow_loopback_http=False)

    def status(self) -> ProviderStatus:
        st = super().status()
        st.note = "APInex OpenAI-compatible gateway (api.apinex.bond/v1 · third-party free/paid tier)."
        return st

    def _stream_read_timeout(self, payload: ChatPayload) -> float:
        return 25.0

    async def list_models(self) -> list[ModelInfo]:
        models = await super().list_models()
        return [m for m in models if _is_chat_candidate_id(m.id)]


class DeepSeekAdapter(OpenAICompatibleBaseAdapter):
    """First-class DeepSeek OpenAI-compatible adapter (api.deepseek.com)."""

    id: ProviderId = "deepseek"
    label = "DeepSeek"
    secret_slot = "deepseek"

    def _base_url(self) -> str:
        return validate_remote_provider_url(self.settings.deepseek_base_url, allow_loopback_http=False)

    def status(self) -> ProviderStatus:
        st = super().status()
        st.note = "DeepSeek direct API (api.deepseek.com · prepaid credits; separate from free web chat)."
        return st

    def _stream_read_timeout(self, payload: ChatPayload) -> float:
        return 25.0

    async def list_models(self) -> list[ModelInfo]:
        try:
            models = await super().list_models()
            if models:
                return [m for m in models if _is_chat_candidate_id(m.id)]
        except ProviderError as exc:
            if exc.status_code not in {404, 405, 501}:
                raise
        return [
            ModelInfo(
                provider="deepseek",
                id="deepseek-v4-pro",
                display_name="deepseek-v4-pro",
                local=False,
                context_length=128_000,
                capabilities_known=True,
            ),
            ModelInfo(
                provider="deepseek",
                id="deepseek-flash",
                display_name="deepseek-flash",
                local=False,
                context_length=128_000,
                capabilities_known=True,
            ),
        ]


class GeminiCloudAdapter(GeminiAdapter):
    """Google Cloud Vertex AI Express Mode (90-day free API key) with generativelanguage fallback."""

    id: ProviderId = "gemini_cloud"
    label = "Gemini Cloud (90-day)"
    local = False
    _EXPRESS_CATALOG: tuple[str, ...] = (
        "gemini-4-hydrogen",
        "gemini-4-helium",
        "gemini-4-carbon",
        "gemini-4-neon",
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3-flash-preview",
        "gemini-3.1-pro-preview",
        "gemini-3.1-flash-lite",
        "gemini-2.5-pro",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
    )

    def _base_url(self) -> str:
        return validate_remote_provider_url(
            self.settings.gemini_cloud_base_url, allow_loopback_http=False
        )

    def _headers(self) -> dict[str, str]:
        key, _ = get_secret("gemini_cloud", self.settings)
        if not key:
            raise ProviderError(
                "Gemini Cloud is not configured. Add GEMINI_CLOUD_API_KEY in Vercel env and Redeploy.",
                provider=self.id,
            )
        return {"x-goog-api-key": key, "Content-Type": "application/json"}

    def status(self) -> ProviderStatus:
        st = get_secret_status("gemini_cloud", self.settings)
        return ProviderStatus(
            id=self.id,
            label=self.label,
            configured=bool(st.configured),
            local=False,
            hosted_disclosure_required=True,
            secret_source=st.source,
            endpoint_host=self.settings.gemini_cloud_base_url,
            verification_status="untested" if st.configured else "not_configured",
            note="Google Cloud / Vertex AI Express Mode (90-day free trial key, global endpoint).",
        )

    async def list_models(self) -> list[ModelInfo]:
        # Try standard Gemini list endpoint first; if Vertex Express Mode rejects it, return official catalog
        headers = self._headers()
        try:
            g_base = validate_remote_provider_url(
                self.settings.gemini_base_url, allow_loopback_http=False
            )
            data = await self._get_json_with_retry(f"{g_base}/models", headers=headers)
            out: list[ModelInfo] = []
            if isinstance(data, dict):
                for item in data.get("models", []):
                    methods = item.get("supportedGenerationMethods") or []
                    if "generateContent" not in methods:
                        continue
                    mid = str(item.get("name", "")).removeprefix("models/")
                    if not mid:
                        continue
                    ctx = item.get("inputTokenLimit")
                    out.append(
                        ModelInfo(
                            provider="gemini_cloud",
                            id=mid,
                            display_name=str(item.get("displayName") or mid),
                            local=False,
                            context_length=int(ctx) if isinstance(ctx, int) else None,
                            capabilities_known=isinstance(ctx, int),
                        )
                    )
            if out:
                return out
        except ProviderError as exc:
            if exc.status_code not in {400, 401, 403, 404, 405}:
                raise
        return [
            ModelInfo(
                provider="gemini_cloud",
                id=mid,
                display_name=mid,
                local=False,
                context_length=1_000_000,
                capabilities_known=True,
            )
            for mid in self._EXPRESS_CATALOG
        ]

    async def stream_chat(self, payload: ChatPayload) -> AsyncIterator[StreamChunk]:
        # Try Vertex AI Express Mode first; cleanly fall back to generativelanguage on 400/403/404
        headers = self._headers()
        safe_model = validate_model_id(payload.model, gemini=True)
        low_m = payload.model.lower()
        no_sys_inst = "antigravity" in low_m or low_m.startswith("gemma-")
        is_heavy = any(t in low_m for t in ("gemini-4", "gemini-3", "-pro", "gemma-4", "flash-latest"))
        raw_filtered = [m for m in payload.messages if m.get("role") in {"user", "assistant"}]
        contents: list[dict[str, Any]] = []
        for idx, m in enumerate(raw_filtered):
            parts: list[dict[str, Any]] = [{"text": m.get("content", "")}]
            if payload.images and idx == len(raw_filtered) - 1 and m.get("role") == "user":
                for img in payload.images[:3]:
                    b64 = img.get("data_b64", "")
                    if b64:
                        parts.append(
                            {"inlineData": {"mimeType": img.get("mime_type", "image/png"), "data": b64}}
                        )
            contents.append({"role": "model" if m.get("role") == "assistant" else "user", "parts": parts})
        if payload.system_prompt and no_sys_inst and contents:
            contents[0]["parts"].insert(0, {"text": f"[Instructions]\n{payload.system_prompt}\n\n"})
        gen_cfg: dict[str, Any] = {
            "maxOutputTokens": max(payload.max_tokens, 4096) if is_heavy else payload.max_tokens,
        }
        if not is_heavy:
            gen_cfg["temperature"] = payload.temperature
        body: dict[str, Any] = {"contents": contents, "generationConfig": gen_cfg}
        if payload.system_prompt and not no_sys_inst:
            body["systemInstruction"] = {"parts": [{"text": payload.system_prompt}]}

        urls = (
            f"{self._base_url()}/models/{safe_model}:streamGenerateContent?alt=sse",
            f"{validate_remote_provider_url(self.settings.gemini_base_url, allow_loopback_http=False)}/models/{safe_model}:streamGenerateContent?alt=sse",
        )
        last_err: ProviderError | None = None
        for idx, url in enumerate(urls):
            emitted_text = False
            emitted_thinking = False
            usage = UsageInfo()
            try:
                ov_t = payload.extra.get("read_timeout_s")
                read_t = (
                    max(5.0, min(55.0, float(ov_t)))
                    if isinstance(ov_t, (int, float))
                    else (30.0 if is_heavy else 15.0)
                )
                async with _safe_client(max(self.settings.nexora_provider_timeout_seconds, read_t + 5.0), stream_read_s=read_t) as client:
                    async with client.stream("POST", url, headers=headers, json=body) as resp:
                        if 300 <= resp.status_code < 400:
                            raise ProviderError(
                                f"Gemini Cloud returned unexpected redirect (HTTP {resp.status_code}).",
                                provider=self.id,
                                status_code=resp.status_code,
                            )
                        if resp.status_code >= 400:
                            txt = (await resp.aread()).decode("utf-8", errors="replace")
                            perr = _normalize_http_error(self.id, resp.status_code, txt)
                            if idx == 0 and resp.status_code in {400, 401, 403, 404}:
                                last_err = perr
                                continue
                            if idx == 1 and last_err is not None:
                                keep_status = last_err.status_code if last_err.status_code in {400, 404} else perr.status_code
                                raise ProviderError(
                                    f"Vertex: {last_err} | Gemini fallback: {perr}",
                                    provider=self.id,
                                    status_code=keep_status,
                                )
                            raise perr
                        async for raw_line in resp.aiter_lines():
                            kind, val = parse_sse_lines(raw_line)
                            if kind != "data" or not val:
                                continue
                            try:
                                obj = json.loads(val)
                            except json.JSONDecodeError:
                                continue
                            um = obj.get("usageMetadata")
                            if isinstance(um, dict):
                                usage.prompt_tokens = um.get("promptTokenCount")
                                usage.completion_tokens = um.get("candidatesTokenCount")
                                usage.total_tokens = um.get("totalTokenCount")
                            cands = obj.get("candidates") or []
                            if cands:
                                cparts = (cands[0].get("content") or {}).get("parts") or []
                                for part in cparts:
                                    if part.get("thought") is True:
                                        if not emitted_text and not emitted_thinking:
                                            emitted_thinking = True
                                            yield StreamChunk(thinking=True)
                                        continue
                                    txt = part.get("text")
                                    if isinstance(txt, str) and txt:
                                        emitted_text = True
                                        yield StreamChunk(delta=txt)
                        if not emitted_text:
                            yield StreamChunk(error="Gemini Cloud stream ended with empty response.", done=True)
                            return
                        yield StreamChunk(
                            done=True,
                            usage=usage if usage.total_tokens is not None else None,
                        )
                        return
            except (httpx.ConnectError, httpx.TimeoutException) as exc:
                raise ProviderError(
                    f"Network error contacting Gemini Cloud: {type(exc).__name__}",
                    provider=self.id,
                    retryable=True,
                ) from exc
        if last_err is not None:
            raise last_err


def build_adapters(
    settings: Settings,
    overrides: dict[str, str] | None = None,
) -> dict[ProviderId, ProviderAdapter]:
    ov = overrides or {}
    return {
        "nvidia": NvidiaNimAdapter(settings),
        "ollama": OllamaAdapter(settings),
        "openrouter": OpenRouterAdapter(settings),
        "groq": GroqAdapter(settings),
        "cloudflare": CloudflareWorkersAIAdapter(settings, account_id=ov.get("cloudflare_account_id", "")),
        "openai": OpenAIAdapter(settings),
        "anthropic": AnthropicAdapter(settings),
        "gemini": GeminiAdapter(settings),
        "gemini_cloud": GeminiCloudAdapter(settings),
        "sarvam": SarvamAdapter(settings),
        "apinex": ApinexAdapter(settings),
        "deepseek": DeepSeekAdapter(settings),
        "custom_openai": CustomOpenAIAdapter(
            settings,
            base_url_override=ov.get("custom_openai_base_url", ""),
            label_override=ov.get("custom_openai_name", ""),
        ),
    }


def monotonic_ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)
