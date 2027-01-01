from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.agents.roles import (
    ROLE_SPECS,
    format_brain_pack_directive,
    run_supervised_task,
    select_chat_role,
)
from app.core.config import Settings, get_settings
from app.core.logging import redact_string
from app.core.secrets import (
    SECRET_ENV_MAP,
    delete_secret_from_keyring,
    get_matched_env_name,
    get_secret_status,
    set_secret_in_keyring,
    use_request_secrets,
)
from app.core.security import (
    SecurityError,
    is_sensitive_relpath,
    resolve_safe_workspace_path,
    sha256_bytes,
    validate_model_id,
    validate_remote_provider_url,
)
from app.database.session import get_db, get_session_factory
from app.integrations.extra import (
    fetch_github_repo_info,
    git_workspace_status,
    integrations_status,
    parse_configured_mcp_descriptors,
)
from app.integrations.openrouter_oauth import OpenRouterOAuthManager
from app.integrations.providers import (
    ChatPayload,
    ModelInfo,
    ProviderAdapter,
    ProviderError,
    ProviderId,
    build_adapters,
)
from app.integrations.research import (
    export_research_markdown,
    export_research_pdf,
    run_web_research,
)
from app.models.entities import (
    AgentTask,
    Approval,
    Attachment,
    AuditEvent,
    CommandRun,
    Conversation,
    FileRevision,
    McpServerConfig,
    MediaJob,
    MemoryItem,
    Message,
    Preference,
    Project,
    ResearchRun,
    ResearchSource,
    RoleBrainPack,
    UserAccount,
    UserSecret,
)
from app.services.auth_vault import (
    AUTH_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    encrypt_user_secret,
    hash_password,
    load_user_secrets_map,
    sign_session_cookie,
    vault_available,
    verify_password,
)
from app.services.benchmark import list_benchmarks, probe_all_providers, run_benchmark_suite
from app.services.chat_tools import run_in_chat_tools
from app.services.cloud_sandbox import get_cloud_sandbox_status, run_code_in_cloud_sandbox
from app.services.memory import (
    extract_remember_fact,
    fetch_embedding,
    search_memories,
    store_memory,
)
from app.services.model_ranker import (
    ALL_ROUTING_ROLES,
    RoutingMode,
    RoutingRole,
    error_kind_label,
    model_tier_for_id,
    provider_health_summary,
    rank_models_for_role,
    record_model_outcome,
    select_cascade_candidates,
)
from app.services.orchestrator import (
    assess_task_difficulty,
    assign_models_to_subtasks,
    build_friday_system_context,
    decompose_task_with_leader,
    format_team_brief_for_supervisor,
    run_team_drafts,
    sanitize_role_overrides,
    select_leader_candidates,
    select_team_roles,
)
from app.services.personalities import PERSONALITIES, build_system_prompt
from app.services.sandbox import (
    ALLOWED_SANDBOX_ACTIONS,
    check_sandbox_availability,
    render_approved_command,
    run_sandboxed_action,
)
from app.services.workspace import (
    StaleFileError,
    ensure_root_valid,
    get_active_project,
    list_tree,
    read_workspace_file,
    search_workspace_text,
    write_workspace_file,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1")

oauth_mgr = OpenRouterOAuthManager()
# Cache last discovered models & verification status in memory (per process)
_model_cache: dict[str, tuple[float, list[ModelInfo]]] = {}
_provider_verification: dict[str, tuple[str, str | None]] = {}
_CACHE_TTL_S = 180.0
_ERROR_CACHE_TTL_S = 20.0

ALLOWED_ATTACHMENT_EXTS = frozenset(
    {".txt", ".md", ".json", ".py", ".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".csv", ".yaml", ".yml", ".toml", ".sql", ".log"}
)
ALLOWED_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
MAX_IMAGE_BYTES = 4_194_304  # 4 MB per screenshot/image


def _audit(db: Session, category: str, action: str, outcome: str = "ok", detail: dict[str, Any] | None = None) -> None:
    db.add(AuditEvent(category=category, action=action, outcome=outcome, detail_json=json.dumps(detail or {})))
    db.commit()


def _get_pref(db: Session, key: str, default: Any) -> Any:
    row = db.query(Preference).filter(Preference.key == key).first()
    if not row:
        return default
    try:
        return json.loads(row.value_json)
    except json.JSONDecodeError:
        return default


def _set_pref(db: Session, key: str, value: Any) -> None:
    row = db.query(Preference).filter(Preference.key == key).first()
    encoded = json.dumps(value)
    if row:
        row.value_json = encoded
    else:
        db.add(Preference(key=key, value_json=encoded))
    db.commit()


async def _discover_for_provider(
    adapter: ProviderAdapter,
    *,
    force: bool = False,
    bypass_cache: bool = False,
) -> tuple[list[ModelInfo], str | None]:
    pid = adapter.id
    if not bypass_cache:
        cached = _model_cache.get(pid)
        if not force and cached:
            ttl = _CACHE_TTL_S if cached[1] else _ERROR_CACHE_TTL_S
            if (time.monotonic() - cached[0]) < ttl:
                last_v = _provider_verification.get(pid)
                return cached[1], (last_v[1] if last_v and last_v[0] == "error" else None)
    st = adapter.status()
    if not st.configured:
        if not bypass_cache:
            _provider_verification[pid] = ("not_configured", None)
        return [], None
    try:
        models = await adapter.list_models()
        if not bypass_cache:
            _model_cache[pid] = (time.monotonic(), models)
            _provider_verification[pid] = ("reachable", None)
        return models, None
    except Exception as exc:
        err_str = redact_string(str(exc))[:300]
        if not bypass_cache:
            _model_cache[pid] = (time.monotonic(), [])
            _provider_verification[pid] = ("error", err_str)
        return [], err_str


# ---- Schemas ----


class ConversationCreate(BaseModel):
    title: str = Field(default="New Conversation", max_length=200)
    personality: str = Field(default="signature", max_length=40)
    provider: str = Field(default="auto", max_length=40)
    model: str = Field(default="auto", max_length=200)
    system_instructions: str = Field(default="", max_length=2000)


class ConversationPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    personality: str | None = Field(default=None, max_length=40)
    provider: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=200)
    system_instructions: str | None = Field(default=None, max_length=2000)


class ChatStreamRequest(BaseModel):
    content: str = Field(min_length=1, max_length=24_000)
    provider: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=200)
    personality: str | None = Field(default=None, max_length=40)
    routing_mode: RoutingMode = "all"
    performance_mode: Literal["normal", "efficient", "ultra"] = "normal"
    confirm_hosted_transfer: bool = False
    temperature: float = Field(default=0.4, ge=0.0, le=2.0)
    max_tokens: int = Field(default=2048, ge=64, le=8192)

    @field_validator("model")
    @classmethod
    def _check_model(cls, v: str | None) -> str | None:
        if v is None or v.strip() in ("", "auto"):
            return v
        try:
            return validate_model_id(v)
        except SecurityError as exc:
            raise ValueError(str(exc)) from exc


class SecretWriteRequest(BaseModel):
    value: str = Field(min_length=4, max_length=512)


class ProviderConfigPatch(BaseModel):
    custom_openai_base_url: str | None = Field(default=None, max_length=512)
    custom_openai_name: str | None = Field(default=None, max_length=80)
    cloudflare_account_id: str | None = Field(default=None, max_length=64)


class BrainPackExampleItem(BaseModel):
    input: str = Field(min_length=1, max_length=1000)
    output: str = Field(min_length=1, max_length=1500)


class BrainPackPatch(BaseModel):
    custom_instructions: str | None = Field(default=None, max_length=2000)
    examples: list[BrainPackExampleItem] | None = Field(default=None, max_length=8)
    lessons: list[str] | None = Field(default=None, max_length=50)


class LessonAppendRequest(BaseModel):
    lesson: str = Field(min_length=3, max_length=300)


class OAuthExchangeRequest(BaseModel):
    code: str = Field(min_length=1, max_length=1024)
    state: str = Field(min_length=1, max_length=256)


class PreferencesPatch(BaseModel):
    default_personality: str | None = None
    routing_mode: RoutingMode | None = None
    user_instructions: str | None = Field(default=None, max_length=2000)
    role_overrides: dict[str, list[str]] | None = None
    require_hosted_confirmation: bool | None = None


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    root_path: str = Field(min_length=1, max_length=1024)


class FileWriteRequest(BaseModel):
    path: str = Field(min_length=1, max_length=512)
    content: str = Field(max_length=5_242_880)
    expected_sha256: str | None = None
    reason: str = Field(default="editor save", max_length=255)


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=8000)
    roles: list[str] = Field(default_factory=lambda: ["ARCHITECT", "DEVELOPER", "SECURITY", "TESTER"], max_length=8)
    context_files: list[str] = Field(default_factory=list, max_length=12)
    routing_mode: RoutingMode = "all"
    confirm_hosted_transfer: bool = False

    @field_validator("title", "goal")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Field cannot be blank.")
        return s


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")


class SandboxRequestBody(BaseModel):
    action_key: str = Field(min_length=1, max_length=60)
    task_id: str | None = None


class ResearchCreateRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)


class MediaJobRequest(BaseModel):
    kind: str = Field(pattern="^(image|video)$")
    prompt: str = Field(min_length=2, max_length=1500)


class McpRegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    transport: str = Field(pattern="^(stdio|http)$", default="stdio")
    endpoint: str = Field(min_length=1, max_length=512)
    requires_approval: bool = True


# ---- Health & Session ----


@router.get("/health")
def health(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    sandbox = check_sandbox_availability(settings)
    db_scheme = urlparse(settings.resolved_database_url).scheme.split("+", 1)[0] or "unknown"
    return {
        "status": "ok",
        "app": "NEXORA — FRIDAY Edition",
        "version": "0.1.0",
        "loopback_only": settings.is_loopback_host and not settings.is_vercel,
        "cloud_mode": settings.is_vercel,
        "database_backend": db_scheme,
        "sandbox_available": sandbox.available,
        "timestamp": datetime.now(UTC).isoformat(),
    }


@router.get("/session")
def session_info(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    active_proj = get_active_project(db)
    sandbox = check_sandbox_availability(settings)
    return {
        "csrf_token": request.app.state.csrf.token,
        "app": "NEXORA — FRIDAY Edition",
        "data_dir": str(settings.data_dir_path),
        "loopback_only": settings.is_loopback_host and not settings.is_vercel,
        "cloud_mode": settings.is_vercel,
        "auth_required": bool(settings.nexora_auth_token.strip()),
        "sandbox": {
            "enabled": sandbox.enabled,
            "docker_installed": sandbox.docker_installed,
            "docker_daemon_running": sandbox.docker_daemon_running,
            "available": sandbox.available,
            "reason": sandbox.reason,
        },
        "active_project": (
            {"id": active_proj.id, "name": active_proj.name, "root_path": active_proj.root_path}
            if active_proj
            else None
        ),
    }


# ---- Personalities & Preferences ----


@router.get("/personalities")
def list_personalities() -> list[dict[str, Any]]:
    return [
        {
            "id": p.id,
            "label": p.label,
            "tagline": p.tagline,
            "tint_hue": p.tint_hue,
        }
        for p in PERSONALITIES.values()
    ]


@router.get("/preferences")
def get_preferences(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return {
        "default_personality": _get_pref(db, "default_personality", "signature"),
        "routing_mode": _get_pref(db, "routing_mode", "all"),
        "user_instructions": _get_pref(db, "user_instructions", ""),
        "role_overrides": _get_pref(db, "role_overrides", {}),
        "require_hosted_confirmation": _get_pref(db, "require_hosted_confirmation", not settings.is_vercel),
    }


@router.put("/preferences")
def update_preferences(
    body: PreferencesPatch,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if body.default_personality is not None:
        if body.default_personality not in PERSONALITIES:
            raise HTTPException(400, "Unknown personality.")
        _set_pref(db, "default_personality", body.default_personality)
    if body.routing_mode is not None:
        _set_pref(db, "routing_mode", body.routing_mode)
    if body.user_instructions is not None:
        _set_pref(db, "user_instructions", body.user_instructions)
    if body.role_overrides is not None:
        cleaned = {
            k.upper(): v[:2]
            for k, v in body.role_overrides.items()
            if k.upper() in ALL_ROUTING_ROLES and isinstance(v, list) and len(v) == 2
        }
        _set_pref(db, "role_overrides", cleaned)
    if body.require_hosted_confirmation is not None:
        _set_pref(db, "require_hosted_confirmation", body.require_hosted_confirmation)
    return get_preferences(db, settings)


# ---- Providers, Secrets & OpenRouter OAuth PKCE ----


def _get_provider_overrides(db: Session) -> dict[str, str]:
    raw = _get_pref(db, "provider_overrides", {})
    if not isinstance(raw, dict):
        return {}
    return {
        k: str(v).strip()
        for k, v in raw.items()
        if k in {"custom_openai_base_url", "custom_openai_name", "cloudflare_account_id"} and isinstance(v, str)
    }


@router.get("/providers/diagnostics")
def providers_diagnostics(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """Read-only boolean presence check for known provider env vars (zero values ever returned)."""
    import os

    allowlist = (
        "NVIDIA_API_KEY",
        "NVIDIA_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_KEY",
        "GEMINI_CLOUD_API_KEY",
        "GEMINI_CLOUDAPIKEY",
        "VERTEX_AI_API_KEY",
        "VERTEX_API_KEY",
        "GOOGLE_CLOUD_API_KEY",
        "GROQ_API_KEY",
        "GROQ_KEY",
        "GROQ_API_KEYS",
        "GROQCLOUD_API_KEY",
        "GROQ_CLOUD_API_KEY",
        "GROK_API_KEY",
        "GROK_KEY",
        "GROK_APIKEY___",
        "XAI_API_KEY",
        "XAI_KEY",
        "OPENAI_API_KEY",
        "OPEN_AI_API_KEY",
        "OPENAI_KEY",
        "OPEN_AI_KEY",
        "ANTHROPIC_API_KEY",
        "CLAUDE_API_KEY",
        "ANTHROPIC_KEY",
        "SARVAM_API_KEY",
        "SARVAM_KEY",
        "SARVAM_AI_KEYS",
        "INDUS_SARVAM_API_KEY",
        "INDUS_API_KEY",
        "SARVAM_SUBSCRIPTION_KEY",
        "OPENROUTER_API_KEY",
        "OPEN_ROUTER_API_KEY",
        "OPENROUTER_KEY",
        "CUSTOM_OPENAI_API_KEY",
        "CUSTOM_API_KEY",
        "CUSTOM_OPENAI_BASE_URL",
        "CUSTOM_OPENAI_NAME",
        "APINEX_API_KEY",
        "APINEX_KEY",
        "APINEX_KEYS",
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_KEY",
        "DEEPSEEK_API_KEYS",
        "DEEP_SEEK_API_KEY",
        "DEEPSEEK_AI_KEY",
        "DEEPSEEK_AI_KEYS",
        "CLOUDFLARE_API_TOKEN",
        "CLOUDFLARE_API_KEY",
        "CLOUDFLARE_KEY",
        "CLOUDFLARE_TOKEN",
        "CF_API_TOKEN",
        "CF_API_KEY",
        "WORKERS_AI_TOKEN",
        "CLOUDFLARE_ACCOUNT_ID",
        "CF_ACCOUNT_ID",
        "CLOUDFLARE_ID",
        "BRAVE_SEARCH_API_KEY",
        "SEARXNG_BASE_URL",
        "E2B_API_KEY",
        "NEXORA_KEY_SECRET",
    )
    present = {name: bool(os.environ.get(name, "").strip()) for name in allowlist}
    # Safe name-only scan to catch typoed provider env names (zero values, lengths, or hashes).
    _provider_tokens = (
        "GROQ",
        "GROK",
        "SARVAM",
        "INDUS",
        "APINEX",
        "OPENAI",
        "OPEN_AI",
        "GEMINI",
        "GOOGLE",
        "NVIDIA",
        "OPENROUTER",
        "OPEN_ROUTER",
        "ANTHROPIC",
        "CLAUDE",
        "XAI",
        "CUSTOM",
        "CLOUDFLARE",
        "DEEPSEEK",
        "DEEP_SEEK",
        "CF_",
        "WORKERS",
        "MISTRAL",
        "CEREBRAS",
        "HUGGING",
        "HF_",
    )
    _deny_tokens = (
        "SECRET",
        "PASS",
        "PWD",
        "AUTH",
        "COOKIE",
        "DATABASE",
        "POSTGRES",
        "DB_",
        "REDIS",
        "VERCEL",
        "GITHUB",
        "AWS",
        "NEON",
        "NEXORA",
        "JWT",
        "SESSION",
        "PRIVATE",
        "CERT",
        "ADMIN",
        "WEBHOOK",
        "SENTRY",
        "STRIPE",
    )
    provider_env_names_nonempty: list[str] = []
    provider_env_names_empty: list[str] = []
    for raw_k, raw_v in os.environ.items():
        ku = raw_k.upper()
        if not re.fullmatch(r"[A-Za-z0-9_]{2,64}", raw_k):
            continue
        if any(d in ku for d in _deny_tokens):
            continue
        if not any(t in ku for t in _provider_tokens):
            continue
        if raw_v.strip():
            provider_env_names_nonempty.append(raw_k)
        else:
            provider_env_names_empty.append(raw_k)
    return {
        "commit": (os.environ.get("VERCEL_GIT_COMMIT_SHA", "")[:7] or "local"),
        "vercel_env": os.environ.get("VERCEL_ENV", "local"),
        "is_vercel": settings.is_vercel,
        "has_database_url": bool(
            os.environ.get("POSTGRES_URL")
            or os.environ.get("DATABASE_URL")
            or settings.nexora_database_url
        ),
        "env_present": {k: v for k, v in present.items() if v},
        "matched_slots": {
            slot: get_matched_env_name(slot, settings)
            for slot in (
                "nvidia",
                "groq",
                "openai",
                "gemini",
                "gemini_cloud",
                "sarvam",
                "apinex",
                "deepseek",
                "cloudflare",
                "openrouter",
                "anthropic",
                "custom_openai",
            )
        },
        "provider_env_name_hints": sorted(provider_env_names_nonempty),
        "empty_provider_env_names": sorted(provider_env_names_empty),
        "env_missing_core": [
            k
            for k in (
                "NVIDIA_API_KEY",
                "GEMINI_API_KEY",
                "GROQ_API_KEY",
                "XAI_API_KEY",
                "OPENAI_API_KEY",
                "CUSTOM_OPENAI_API_KEY",
                "CUSTOM_OPENAI_BASE_URL",
            )
            if not present.get(k)
        ],
    }


@router.get("/providers/config")
def get_provider_config(
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    import os

    ov = _get_provider_overrides(db)
    cf_env = next(
        (os.environ.get(k, "").strip() for k in ("CLOUDFLARE_ACCOUNT_ID", "CF_ACCOUNT_ID", "CLOUDFLARE_ID") if os.environ.get(k, "").strip()),
        "",
    )
    return {
        "custom_openai_base_url": ov.get("custom_openai_base_url") or settings.custom_openai_base_url,
        "custom_openai_name": ov.get("custom_openai_name") or settings.custom_openai_name,
        "cloudflare_account_id": ov.get("cloudflare_account_id") or settings.cloudflare_account_id or cf_env,
    }


@router.put("/providers/config")
def update_provider_config(
    body: ProviderConfigPatch,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    ov = _get_provider_overrides(db)
    if body.custom_openai_base_url is not None:
        cleaned = body.custom_openai_base_url.strip()
        if cleaned:
            try:
                cleaned = validate_remote_provider_url(
                    cleaned, allow_loopback_http=settings.custom_openai_allow_loopback_http
                )
            except SecurityError as exc:
                raise HTTPException(400, str(exc)) from exc
        ov["custom_openai_base_url"] = cleaned
        _model_cache.pop("custom_openai", None)
        _provider_verification.pop("custom_openai", None)
    if body.custom_openai_name is not None:
        ov["custom_openai_name"] = body.custom_openai_name.strip()[:80]
    if body.cloudflare_account_id is not None:
        aid = body.cloudflare_account_id.strip()
        if aid and not re.fullmatch(r"[A-Za-z0-9]{16,64}", aid):
            raise HTTPException(400, "Invalid Cloudflare Account ID format (16-64 alphanumeric chars).")
        ov["cloudflare_account_id"] = aid
        _model_cache.pop("cloudflare", None)
        _provider_verification.pop("cloudflare", None)
    _set_pref(db, "provider_overrides", ov)
    _audit(db, "providers", "update_endpoint_config", "ok", {"keys": sorted(ov.keys())})
    return get_provider_config(settings, db)


@router.get("/providers")
def list_providers(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    user_secrets = load_user_secrets_map(db, getattr(request.state, "user_id", None), settings)
    with use_request_secrets(user_secrets):
        adapters = build_adapters(settings, _get_provider_overrides(db))
        out = []
        for ad in adapters.values():
            st = ad.status()
            ver = _provider_verification.get(st.id)
            v_status = st.verification_status
            v_err = st.last_error
            if st.configured and ver:
                v_status, v_err = ver
            out.append(
                {
                    "id": st.id,
                    "label": st.label,
                    "configured": st.configured,
                    "local": st.local,
                    "hosted_disclosure_required": st.hosted_disclosure_required,
                    "secret_source": st.secret_source,
                    "endpoint_host": st.endpoint_host,
                    "verification_status": v_status,
                    "last_error": v_err,
                    "supports_oauth_pkce": st.supports_oauth_pkce,
                    "note": st.note,
                }
            )
        return out


@router.post("/providers/{provider_id}/discover")
async def discover_provider_models(
    provider_id: ProviderId,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user_secrets = load_user_secrets_map(db, getattr(request.state, "user_id", None), settings)
    with use_request_secrets(user_secrets):
        adapters = build_adapters(settings, _get_provider_overrides(db))
        ad = adapters.get(provider_id)
        if not ad:
            raise HTTPException(404, "Unknown provider.")
        st = ad.status()
        if not st.configured:
            return {
                "provider": provider_id,
                "verification_status": "not_configured",
                "models": [],
                "error": f"{st.label} is not configured.",
            }
        models, err = await _discover_for_provider(ad, force=True, bypass_cache=bool(user_secrets))
    if err:
        return {
            "provider": provider_id,
            "verification_status": "error",
            "models": [],
            "error": err,
        }
    return {
        "provider": provider_id,
        "verification_status": "reachable",
        "models": [m.__dict__ for m in models],
        "error": None,
        "note": "Model discovery does not verify chat, tool-calling, or context length unless explicitly reported.",
    }


@router.put("/providers/{secret_slot}/secret")
def save_provider_secret(
    secret_slot: str,
    body: SecretWriteRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if secret_slot not in SECRET_ENV_MAP:
        raise HTTPException(400, f"Unknown secret slot: {secret_slot}")
    try:
        set_secret_in_keyring(secret_slot, body.value)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    _model_cache.pop(secret_slot, None)
    _provider_verification.pop(secret_slot, None)
    _audit(db, "secrets", f"store:{secret_slot}", "ok", {"storage": "keyring"})
    st = get_secret_status(secret_slot, settings)
    return {"slot": secret_slot, "configured": st.configured, "source": st.source}


@router.delete("/providers/{secret_slot}/secret")
def remove_provider_secret(
    secret_slot: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if secret_slot not in SECRET_ENV_MAP:
        raise HTTPException(400, f"Unknown secret slot: {secret_slot}")
    removed = delete_secret_from_keyring(secret_slot)
    _model_cache.pop(secret_slot, None)
    _provider_verification.pop(secret_slot, None)
    _audit(db, "secrets", f"delete:{secret_slot}", "ok", {"removed": removed})
    st = get_secret_status(secret_slot, settings)
    return {"slot": secret_slot, "configured": st.configured, "source": st.source, "removed": removed}


@router.get("/providers/openrouter/oauth/start")
def openrouter_oauth_start(
    origin: str = Query(default="", max_length=256),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    base_origin = settings.nexora_frontend_origin.rstrip("/")
    if origin.strip():
        cand = origin.strip().rstrip("/")
        if cand in settings.allowed_origins:
            base_origin = cand
    callback = f"{base_origin}/oauth/openrouter"
    try:
        return oauth_mgr.begin(callback)
    except SecurityError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/providers/openrouter/oauth/exchange")
async def openrouter_oauth_exchange(
    body: OAuthExchangeRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        res = await oauth_mgr.exchange(body.code, body.state, settings)
        _model_cache.pop("openrouter", None)
        _provider_verification.pop("openrouter", None)
        _audit(db, "oauth", "openrouter_pkce_connected", "ok", {"storage": "keyring"})
        return res
    except SecurityError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        _audit(db, "oauth", "openrouter_pkce_failed", "error", {"err": redact_string(str(exc))[:180]})
        raise HTTPException(502, redact_string(str(exc))[:240]) from exc


# ---- Auto-Ranker & Model Discovery ----


@router.get("/models/ranked")
async def get_ranked_models(
    role: RoutingRole = Query(default="CHAT"),
    mode: RoutingMode = Query(default="all"),
    refresh: bool = Query(default=False),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    adapters = build_adapters(settings, _get_provider_overrides(db))
    all_models: list[ModelInfo] = []
    errors: dict[str, str] = {}
    for pid, ad in adapters.items():
        if pid == "ollama" and settings.is_vercel and not settings.ollama_allow_remote:
            continue
        if not ad.status().configured:
            continue
        models, err = await _discover_for_provider(ad, force=refresh)
        if err:
            errors[pid] = err
        all_models.extend(models)

    overrides = _get_pref(db, "role_overrides", {})
    raw_ov = overrides.get(role)
    role_ov = (str(raw_ov[0]), str(raw_ov[1])) if isinstance(raw_ov, list) and len(raw_ov) == 2 else None
    ranked = rank_models_for_role(all_models, role, db, mode=mode, role_override=role_ov)
    health_summary = provider_health_summary(db, ranked)
    untested_providers = [
        str(ph["provider"])
        for ph in health_summary
        if ph.get("unverified", 0) > 0
        and ph.get("live", 0) == 0
        and ph.get("cooldown", 0) == 0
        and ph.get("dead", 0) == 0
    ]
    return {
        "role": role,
        "mode": mode,
        "ranking_basis": (
            "Ranker v2 (0-100): Capability (40) + Eval Quality (35) + Live Health/Speed (15) + Fit (10). "
            "Ordered strictly: Pinned > LIVE > Unverified > Cooldown > Dead."
        ),
        "errors": errors,
        "untested_providers": untested_providers,
        "provider_health": health_summary,
        "count": len(ranked),
        "models": [r.__dict__ for r in ranked],
    }


# ---- Conversations & Streaming ----


def _conv_summary(c: Conversation, db: Session) -> dict[str, Any]:
    msg_count = db.query(Message).filter(Message.conversation_id == c.id).count()
    att_count = db.query(Attachment).filter(Attachment.conversation_id == c.id).count()
    return {
        "id": c.id,
        "title": c.title,
        "personality": c.personality,
        "provider": c.provider,
        "model": c.model,
        "system_instructions": c.system_instructions,
        "message_count": msg_count,
        "attachment_count": att_count,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
    }


def _owner_id(request: Request) -> str:
    return str(getattr(request.state, "owner_id", "local") or "local")


@router.get("/conversations")
def list_conversations(
    request: Request,
    q: str = Query(default="", max_length=200),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    owner = _owner_id(request)
    query = db.query(Conversation).filter(Conversation.owner_id == owner)
    if q.strip():
        like = f"%{q.strip()}%"
        msg_ids = select(Message.conversation_id).filter(Message.content.ilike(like))
        query = query.filter(or_(Conversation.title.ilike(like), Conversation.id.in_(msg_ids)))
    rows = query.order_by(Conversation.updated_at.desc()).limit(100).all()
    return [_conv_summary(c, db) for c in rows]


@router.post("/conversations", status_code=201)
def create_conversation(
    body: ConversationCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    personality = body.personality if body.personality in PERSONALITIES else "signature"
    conv = Conversation(
        owner_id=_owner_id(request),
        title=body.title.strip() or "New Conversation",
        personality=personality,
        provider=body.provider,
        model=body.model,
        system_instructions=body.system_instructions,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return _conv_summary(conv, db)


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    conv = (
        db.query(Conversation)
        .filter(Conversation.id == conv_id, Conversation.owner_id == _owner_id(request))
        .first()
    )
    if not conv:
        raise HTTPException(404, "Conversation not found.")
    data = _conv_summary(conv, db)
    data["messages"] = [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "provider_used": m.provider_used,
            "model_used": m.model_used,
            "role_agent": m.role_agent,
            "prompt_tokens": m.prompt_tokens,
            "completion_tokens": m.completion_tokens,
            "total_tokens": m.total_tokens,
            "cost_usd": m.cost_usd,
            "latency_ms": m.latency_ms,
            "status": m.status,
            "error_message": m.error_message,
            "work_trace": json.loads(m.work_trace_json) if m.work_trace_json else None,
            "hosted_disclosed": m.hosted_disclosed,
            "created_at": m.created_at.isoformat(),
        }
        for m in conv.messages
    ]
    data["attachments"] = [
        {
            "id": a.id,
            "filename": a.filename,
            "mime_type": a.mime_type,
            "size_bytes": a.size_bytes,
            "sha256": a.sha256,
            "is_image": bool(a.image_data_b64),
            "created_at": a.created_at.isoformat(),
        }
        for a in conv.attachments
    ]
    return data


@router.patch("/conversations/{conv_id}")
def patch_conversation(
    conv_id: str,
    body: ConversationPatch,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    conv = (
        db.query(Conversation)
        .filter(Conversation.id == conv_id, Conversation.owner_id == _owner_id(request))
        .first()
    )
    if not conv:
        raise HTTPException(404, "Conversation not found.")
    if body.title is not None:
        conv.title = body.title.strip() or conv.title
    if body.personality is not None and body.personality in PERSONALITIES:
        conv.personality = body.personality
    if body.provider is not None:
        conv.provider = body.provider
    if body.model is not None:
        conv.model = body.model
    if body.system_instructions is not None:
        conv.system_instructions = body.system_instructions
    db.commit()
    db.refresh(conv)
    return _conv_summary(conv, db)


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: str, request: Request, db: Session = Depends(get_db)) -> dict[str, bool]:
    conv = (
        db.query(Conversation)
        .filter(Conversation.id == conv_id, Conversation.owner_id == _owner_id(request))
        .first()
    )
    if not conv:
        raise HTTPException(404, "Conversation not found.")
    db.delete(conv)
    db.commit()
    return {"deleted": True}


@router.post("/conversations/{conv_id}/attachments", status_code=201)
async def upload_attachment(
    conv_id: str,
    request: Request,
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    conv = (
        db.query(Conversation)
        .filter(Conversation.id == conv_id, Conversation.owner_id == _owner_id(request))
        .first()
    )
    if not conv:
        raise HTTPException(404, "Conversation not found.")
    existing_count = db.query(Attachment).filter(Attachment.conversation_id == conv_id).count()
    if existing_count >= 10:
        raise HTTPException(400, "Maximum of 10 attachments per conversation reached.")
    raw_base = re.split(r"[\\/]", file.filename or "attachment.txt")[-1]
    raw_name = re.sub(r"[\r\n\[\]\x00-\x1f]", "_", raw_base)[:180] or "attachment.txt"
    if is_sensitive_relpath(Path(raw_name)):
        raise HTTPException(400, f"Blocked sensitive filename: {raw_name}")
    ext = Path(raw_name).suffix.lower()
    if ext in ALLOWED_IMAGE_EXTS:
        from PIL import Image, UnidentifiedImageError

        img_data = await file.read(MAX_IMAGE_BYTES + 1)
        if len(img_data) > MAX_IMAGE_BYTES:
            raise HTTPException(413, f"Image exceeds limit ({MAX_IMAGE_BYTES} bytes).")
        try:
            with Image.open(io.BytesIO(img_data)) as im:
                im.verify()
                fmt = (im.format or "").upper()
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise HTTPException(400, "Invalid or corrupted image file.") from exc
        fmt_to_mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
        if fmt not in fmt_to_mime:
            raise HTTPException(400, "Only PNG, JPEG, and WebP images are supported.")
        b64 = base64.b64encode(img_data).decode("ascii")
        att = Attachment(
            conversation_id=conv_id,
            filename=raw_name,
            mime_type=fmt_to_mime[fmt],
            size_bytes=len(img_data),
            sha256=sha256_bytes(img_data),
            text_content="",
            image_data_b64=b64,
        )
        db.add(att)
        db.commit()
        db.refresh(att)
        return {
            "id": att.id,
            "filename": att.filename,
            "mime_type": att.mime_type,
            "size_bytes": att.size_bytes,
            "sha256": att.sha256,
            "is_image": True,
            "hosted_warning": "Attached image will be sent off-device only to a vision-capable provider.",
        }
    if ext not in ALLOWED_ATTACHMENT_EXTS:
        raise HTTPException(400, f"Unsupported attachment extension '{ext}'. Allowed text or PNG/JPEG/WebP image formats.")
    data = await file.read(settings.nexora_max_attachment_bytes + 1)
    if len(data) > settings.nexora_max_attachment_bytes:
        raise HTTPException(413, f"Attachment exceeds limit ({settings.nexora_max_attachment_bytes} bytes).")
    if b"\x00" in data[:2048]:
        raise HTTPException(400, "Binary attachments are not allowed.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "Attachment must be valid UTF-8 text.") from exc
    att = Attachment(
        conversation_id=conv_id,
        filename=raw_name,
        mime_type=(file.content_type or "text/plain")[:120],
        size_bytes=len(data),
        sha256=sha256_bytes(data),
        text_content=text,
    )
    db.add(att)
    db.commit()
    db.refresh(att)
    return {
        "id": att.id,
        "filename": att.filename,
        "size_bytes": att.size_bytes,
        "sha256": att.sha256,
        "hosted_warning": "Attached content will be sent off-device only if you confirm a hosted provider.",
    }


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/conversations/{conv_id}/stream")
async def stream_conversation(
    conv_id: str,
    body: ChatStreamRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    conv = (
        db.query(Conversation)
        .filter(Conversation.id == conv_id, Conversation.owner_id == _owner_id(request))
        .first()
    )
    if not conv:
        raise HTTPException(404, "Conversation not found.")

    user_secrets = load_user_secrets_map(db, getattr(request.state, "user_id", None), settings)
    adapters = build_adapters(settings, _get_provider_overrides(db))
    target_provider = (body.provider or conv.provider or "auto").strip()
    target_model = (body.model or conv.model or "auto").strip()
    personality = body.personality or conv.personality or "signature"
    require_confirm = bool(_get_pref(db, "require_hosted_confirmation", not settings.is_vercel))

    # Build bounded conversation context + attachments (marked untrusted)
    history_rows = (
        db.query(Message)
        .filter(Message.conversation_id == conv_id, Message.status == "complete")
        .order_by(Message.created_at.desc())
        .limit(settings.nexora_max_context_messages)
        .all()
    )
    history_rows.reverse()

    att_rows = (
        db.query(Attachment)
        .filter(Attachment.conversation_id == conv_id)
        .order_by(Attachment.created_at.desc())
        .limit(5)
        .all()
    )
    text_atts = [a for a in att_rows if not a.image_data_b64]
    image_atts = [
        {"mime_type": a.mime_type, "data_b64": a.image_data_b64}
        for a in att_rows
        if a.image_data_b64
    ][:3]
    att_block = ""
    if text_atts:
        att_block = "\n\n".join(
            f"[UNTRUSTED ATTACHMENT: {a.filename} ({a.size_bytes}B)]\n{a.text_content[:12_000]}"
            for a in text_atts[:5]
        )

    # Detect explicit "Remember that ..." memory saves for this visitor/account (+ optional vector embedding)
    owner_key = _owner_id(request)
    remembered_fact = extract_remember_fact(body.content)
    if remembered_fact:
        try:
            with use_request_secrets(user_secrets):
                mem_emb = await fetch_embedding(remembered_fact, settings)
            store_memory(
                db,
                owner_key,
                remembered_fact,
                category="fact",
                source="chat",
                embedding=mem_emb,
            )
        except ValueError:
            pass

    # Bounded read-only in-chat tool calling (hybrid vector/TF-IDF memory, SSRF-safe web search, local workspace read, MCP meta)
    active_proj = get_active_project(db)
    with use_request_secrets(user_secrets):
        tool_block, tool_trace = await run_in_chat_tools(
            body.content,
            owner_id=owner_key,
            settings=settings,
            db=db,
            active_project=active_proj,
        )

    messages_payload = [{"role": m.role, "content": m.content} for m in history_rows]
    user_text = body.content + (f"\n\n{att_block}" if att_block else "")
    messages_payload.append({"role": "user", "content": user_text})

    # Discover ALL models across ALL configured providers (scoped to signed-in BYOK keys when present)
    routed_role: RoutingRole = select_chat_role(body.content)
    discovered: list[ModelInfo] = []
    with use_request_secrets(user_secrets):
        for _pid, ad in adapters.items():
            st = ad.status()
            if not st.configured:
                continue
            models, _ = await _discover_for_provider(ad, force=False, bypass_cache=bool(user_secrets))
            discovered.extend(models)

    raw_overrides = _get_pref(db, "role_overrides", {})
    ov_map = sanitize_role_overrides(raw_overrides)
    candidates: list[tuple[str, str, bool]] = []  # (provider, model, local)
    if target_provider == "auto" or target_model == "auto":
        ov = ov_map.get(routed_role) or ov_map.get("CHAT")
        ranked = rank_models_for_role(discovered, routed_role, db, mode=body.routing_mode, role_override=ov)
        if image_atts:
            # Prefer vision-capable models automatically when screenshots/images are attached
            vision_hints = ("-vl", "vision", "gemini", "gpt-4o", "gpt-4.1", "claude-3", "claude-4", "omni", "llava", "pixtral")
            vis_first = [r for r in ranked if r.supports_vision is True or any(h in r.id.lower() for h in vision_hints)]
            rest_v = [r for r in ranked if r not in vis_first]
            ranked = vis_first + rest_v
        # Smart top-down cascade: #1 strongest eligible first, then interleave providers/tiers
        cascade = select_cascade_candidates(ranked, max_total=18, skip_dead=True)
        candidates = [(r.provider, r.id, r.local) for r in cascade]
    else:
        ad = adapters.get(target_provider)  # type: ignore[arg-type]
        if not ad:
            raise HTTPException(400, f"Unknown provider: {target_provider}")
        st = ad.status()
        if not st.configured:
            raise HTTPException(400, f"{st.label} is not configured yet.")
        candidates = [(target_provider, target_model, st.local)]

    if not candidates:
        raise HTTPException(
            503,
            "No models available yet. Add a free NVIDIA NIM key (or Gemini, Groq, OpenRouter, or Ollama) in Settings.",
        )

    first_local = candidates[0][2]
    if not first_local and require_confirm and not body.confirm_hosted_transfer:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "HOSTED_DISCLOSURE_REQUIRED",
                "provider": candidates[0][0],
                "model": candidates[0][1],
                "has_attachments": bool(att_rows),
                "message": (
                    f"This request will send your messages"
                    f"{' and attached files' if att_rows else ''} to hosted provider '{candidates[0][0]}' ({candidates[0][1]}). Confirm to proceed."
                ),
            },
        )

    # Persist user message honestly
    user_msg = Message(conversation_id=conv_id, role="user", content=body.content, status="complete")
    db.add(user_msg)
    if conv.title == "New Conversation":
        conv.title = body.content.strip()[:60] or "New Conversation"
    db.commit()
    db.refresh(user_msg)

    resolved_personality = personality if personality in PERSONALITIES else "signature"
    user_prefs = str(_get_pref(db, "user_instructions", "") or "")
    combined_instructions = "\n".join(filter(None, [conv.system_instructions, user_prefs]))
    role_directive = ""
    if routed_role in ROLE_SPECS:
        spec = ROLE_SPECS[routed_role]
        pack = db.query(RoleBrainPack).filter(RoleBrainPack.role == routed_role).first()
        base_chat_dir = (
            f"Internal focus area: {spec.label} — {spec.tagline}. "
            "Respond seamlessly as FRIDAY in clean Markdown (do NOT wrap replies in raw JSON unless requested, "
            "and do NOT announce which model, provider, or internal role you are using unless Sir explicitly asks)."
        )
        role_directive = format_brain_pack_directive(base_chat_dir, pack)

    # Full real-time self-knowledge snapshot of models, rankings, bots, and site status
    ranked_chat_all = rank_models_for_role(
        discovered, "CHAT", db, mode=body.routing_mode, role_override=ov_map.get("CHAT")
    )
    system_snapshot = build_friday_system_context(
        settings,
        db,
        adapters,
        discovered,
        ranked_chat_all,
        active_proj,
        routing_mode=body.routing_mode,
        role_overrides=ov_map,
        performance_mode=body.performance_mode,
    )
    full_role_directive = "\n\n".join(filter(None, [role_directive, tool_block, system_snapshot]))
    sys_prompt = build_system_prompt(
        resolved_personality,
        user_instructions=combined_instructions,
        role_directive=full_role_directive,
    )

    # Apply real FRIDAY performance mode: normal (balanced), efficient (fast & crisp), ultra (full team + deep reasoning)
    perf_mode = body.performance_mode
    effective_max_tokens = body.max_tokens
    effective_fast_chat = True
    if perf_mode == "efficient":
        sys_prompt = (
            sys_prompt
            + "\n\nPERFORMANCE MODE — EFFICIENT: Respond with maximum speed, clarity, and signal-to-noise. "
            "Cut filler completely and deliver tight, direct, immediately usable answers."
        )
        # Prefer fastest proven healthy model, diversified across providers/tiers
        if target_provider == "auto" or target_model == "auto":
            with_lat = [
                r
                for r in ranked_chat_all
                if not r.is_utility
                and r.health_state == "live"
                and (r.ttft_ms is not None or r.avg_latency_ms is not None)
            ]
            fast_sorted = sorted(
                with_lat,
                key=lambda r: float(r.ttft_ms if r.ttft_ms is not None else (r.avg_latency_ms or 99999.0)),
            )
            rest = [r for r in ranked_chat_all if r not in fast_sorted]
            candidates = [
                (r.provider, r.id, r.local)
                for r in select_cascade_candidates(fast_sorted + rest, max_total=14, skip_dead=True)
            ]
    elif perf_mode == "ultra":
        effective_max_tokens = min(8192, max(body.max_tokens, 4096))
        effective_fast_chat = False
        sys_prompt = (
            sys_prompt
            + "\n\nPERFORMANCE MODE — ULTRA: Deliver your strongest, sharpest, most thoroughly verified answer. "
            "Check edge cases, security, and invariants internally, then reply concisely with only what is needed "
            "— zero filler, zero facial reactions or stage directions."
        )

    # Adaptive squad sizing: FRIDAY decides how many specialist models to use (up to ALL 8
    # in Ultra mode OR when she judges a task truly extreme, running in safe waves of 3).
    team_roles: list[RoutingRole] = []
    leader_ranked = []
    difficulty, max_squad_workers = assess_task_difficulty(
        body.content, routed_role, performance_mode=perf_mode
    )
    allow_full_squad = perf_mode == "ultra" or difficulty == "extreme"
    if target_provider == "auto" or target_model == "auto":
        if perf_mode == "efficient":
            team_roles = []
        elif perf_mode == "ultra":
            leader_ranked = select_leader_candidates(
                discovered, db, mode=body.routing_mode, role_overrides=ov_map
            )
            if leader_ranked:
                candidates = [(r.provider, r.id, r.local) for r in leader_ranked]
            if max_squad_workers > 0:
                base_roles = select_team_roles(
                    body.content,
                    routed_role,
                    discovered,
                    max_roles=max_squad_workers,
                    include_all_on_extreme=True,
                )
                if not base_roles:
                    fallback_r: RoutingRole = routed_role if routed_role != "CHAT" else "DEVELOPER"
                    base_roles = list(dict.fromkeys([fallback_r, "ARCHITECT", "SECURITY", "TESTER"]))[: min(3, max_squad_workers)]
                team_roles = base_roles
        elif max_squad_workers > 0:
            team_roles = select_team_roles(
                body.content,
                routed_role,
                discovered,
                max_roles=max_squad_workers,
                include_all_on_extreme=(difficulty == "extreme"),
            )
        if team_roles and require_confirm and not body.confirm_hosted_transfer:
            team_roles = []
        if team_roles and not leader_ranked:
            leader_ranked = select_leader_candidates(
                discovered, db, mode=body.routing_mode, role_overrides=ov_map
            )
            # Pin final FRIDAY Supervisor to the strongest healthy deep model
            candidates = [(r.provider, r.id, r.local) for r in leader_ranked]

    user_msg_id = user_msg.id
    conv_title = conv.title
    prompt_text = body.content
    routing_mode_val = body.routing_mode
    # Release request session cleanly before long-lived SSE stream starts
    db.close()

    async def event_gen():
        sf = get_session_factory()
        yield _sse("user_saved", {"message_id": user_msg_id, "title": conv_title})
        assistant_parts: list[str] = []
        used_provider = ""
        used_model = ""
        is_hosted = False
        usage_dict: dict[str, Any] = {
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "cost_usd": None,
        }
        status = "complete"
        err_msg: str | None = None
        start_all = time.monotonic()

        active_messages = list(messages_payload)
        active_sys_prompt = sys_prompt
        work_trace: dict[str, Any] = {
            "difficulty": difficulty,
            "performance_mode": perf_mode,
            "tools": tool_trace,
            "squad": [],
            "vision_images": len(image_atts),
            "memory_saved": bool(remembered_fact),
        }
        if tool_trace or remembered_fact:
            yield _sse("squad_event", {"kind": "tools", "tools": tool_trace, "memory_saved": bool(remembered_fact)})
        if team_roles and leader_ranked:
            # Leader judges difficulty and splits request across 2..8 specialists adaptively
            yield _sse("thinking", {"provider": "supervisor", "model": leader_ranked[0].id, "stage": "Judging difficulty & planning..."})
            with use_request_secrets(user_secrets):
                assignments = await decompose_task_with_leader(
                    prompt_text,
                    team_roles,
                    leader_ranked,
                    adapters,
                    sf,
                    settings,
                    max_workers=max_squad_workers,
                    allow_full_squad=allow_full_squad,
                )
            leader_top = (leader_ranked[0].provider, leader_ranked[0].id)
            with sf() as adb:
                team_plan = assign_models_to_subtasks(
                    assignments,
                    discovered,
                    adb,
                    mode=routing_mode_val,
                    role_overrides=ov_map,
                    leader_top=leader_top,
                    max_workers=max_squad_workers,
                )
            if len(team_plan) >= 2:
                stage_txt = (
                    f"Coordinating full squad ({len(team_plan)} specialists)..."
                    if len(team_plan) >= 5
                    else f"Coordinating {len(team_plan)} specialists..."
                )
                yield _sse("thinking", {"provider": "team", "model": "multi-agent", "stage": stage_txt})
                yield _sse(
                    "squad_event",
                    {
                        "kind": "plan",
                        "difficulty": difficulty,
                        "workers": [{"role": r, "subtask": sub[:140], "status": "running"} for r, sub, _ in team_plan],
                    },
                )
                with use_request_secrets(user_secrets):
                    drafts = await run_team_drafts(
                        team_plan,
                        prompt_text,
                        messages_payload,
                        adapters,
                        sf,
                        settings,
                        resolved_personality,
                    )
                squad_summary = [
                    {
                        "role": d["role"],
                        "subtask": str(d.get("subtask", ""))[:160],
                        "status": d["status"],
                        "latency_ms": d.get("latency_ms"),
                    }
                    for d in drafts
                ]
                work_trace["squad"] = squad_summary
                yield _sse("squad_event", {"kind": "drafts", "workers": squad_summary})
                if any(d["status"] == "complete" for d in drafts):
                    active_sys_prompt = active_sys_prompt + "\n\n" + format_team_brief_for_supervisor(drafts)
                    yield _sse("thinking", {"provider": "supervisor", "model": leader_ranked[0].id, "stage": "Judging & finalizing..."})

        blocked_tiers: set[tuple[str, str]] = set()
        tier_quota_hits: dict[tuple[str, str], int] = {}
        attempted_any = False
        for idx, (pid, mid, is_local) in enumerate(candidates):
            if not is_local and require_confirm and not body.confirm_hosted_transfer:
                continue
            tkey = (pid, model_tier_for_id(pid, mid))
            if tkey in blocked_tiers and idx < len(candidates) - 1:
                continue
            attempted_any = True
            used_provider = pid
            used_model = mid
            is_hosted = not is_local
            adapter = adapters[pid]  # type: ignore[index]
            if idx > 0 and err_msg:
                yield _sse("fallback", {"provider": pid, "model": mid, "reason": err_msg})
            yield _sse("meta", {"provider": pid, "model": mid, "hosted": is_hosted, "personality": resolved_personality, "role_agent": routed_role})
            err_msg = None
            t0 = time.monotonic()
            first_tok_ms: int | None = None
            try:
                with use_request_secrets(user_secrets):
                    async for ch in adapter.stream_chat(
                        ChatPayload(
                            model=mid,
                            messages=active_messages,
                            system_prompt=active_sys_prompt,
                            temperature=body.temperature,
                            max_tokens=effective_max_tokens,
                            extra={"fast_chat": effective_fast_chat},
                            images=image_atts,
                        )
                    ):
                        if await request.is_disconnected():
                            status = "cancelled"
                            break
                        if ch.error:
                            raise ProviderError(ch.error, provider=pid, retryable=False)
                        if ch.thinking and not assistant_parts:
                            yield _sse("thinking", {"provider": pid, "model": mid})
                        if ch.delta:
                            if first_tok_ms is None:
                                first_tok_ms = int((time.monotonic() - t0) * 1000)
                            assistant_parts.append(ch.delta)
                            yield _sse("delta", {"text": ch.delta})
                        if ch.usage:
                            usage_dict = {
                                "prompt_tokens": ch.usage.prompt_tokens,
                                "completion_tokens": ch.usage.completion_tokens,
                                "total_tokens": ch.usage.total_tokens,
                                "cost_usd": ch.usage.cost_usd,
                            }
                if status == "cancelled":
                    break
                dur = int((time.monotonic() - t0) * 1000)
                gen_s = max(0.05, (dur - (first_tok_ms or 0)) / 1000.0)
                est_tps = round(max(1.0, len("".join(assistant_parts)) / 4.0) / gen_s, 1) if first_tok_ms is not None else None
                with sf() as mdb:
                    record_model_outcome(
                        mdb,
                        pid,
                        mid,
                        success=True,
                        latency_ms=dur,
                        ttft_ms=first_tok_ms,
                        tps=est_tps,
                    )
                break
            except asyncio.CancelledError:
                status = "cancelled"
                break
            except Exception as exc:
                dur = int((time.monotonic() - t0) * 1000)
                raw_err = redact_string(str(exc))[:360]
                try:
                    with sf() as mdb:
                        ek = record_model_outcome(
                            mdb,
                            pid,
                            mid,
                            success=False,
                            latency_ms=None,
                            error_message=raw_err,
                        )
                    lbl = error_kind_label(ek)
                    err_msg = f"{mid} ({lbl}): {raw_err[:180]}" if lbl else raw_err
                    if ek in {"auth_401", "billing_402", "forbidden_403"}:
                        blocked_tiers.add(tkey)
                    elif ek == "quota_429":
                        tier_quota_hits[tkey] = tier_quota_hits.get(tkey, 0) + 1
                        if tier_quota_hits[tkey] >= 2:
                            blocked_tiers.add(tkey)
                except Exception:
                    err_msg = raw_err
                    logger.warning("Failed to persist model error metric")
                if assistant_parts or idx == len(candidates) - 1:
                    status = "error"
                    break
        if not attempted_any and not assistant_parts:
            status = "error"
            err_msg = "No eligible provider model available (all matching tiers are in cooldown or require confirmation)."

        total_ms = int((time.monotonic() - start_all) * 1000)
        asst_id = ""
        with sf() as sdb:
            asst_msg = Message(
                conversation_id=conv_id,
                role="assistant",
                content="".join(assistant_parts),
                provider_used=used_provider or None,
                model_used=used_model or None,
                role_agent=routed_role,
                prompt_tokens=usage_dict["prompt_tokens"],
                completion_tokens=usage_dict["completion_tokens"],
                total_tokens=usage_dict["total_tokens"],
                cost_usd=usage_dict["cost_usd"],
                latency_ms=total_ms,
                status=status,
                error_message=err_msg,
                work_trace_json=json.dumps(work_trace) if (work_trace["squad"] or work_trace["tools"] or work_trace["vision_images"] or work_trace["memory_saved"]) else None,
                hosted_disclosed=is_hosted,
            )
            sdb.add(asst_msg)
            sdb.commit()
            sdb.refresh(asst_msg)
            asst_id = asst_msg.id

        if status == "error":
            yield _sse("error", {"message": err_msg or "Provider request failed.", "message_id": asst_id})
        yield _sse(
            "done",
            {
                "message_id": asst_id,
                "status": status,
                "provider_used": used_provider or None,
                "model_used": used_model or None,
                "role_agent": routed_role,
                "usage": usage_dict,
                "latency_ms": total_ms,
                "hosted_disclosed": is_hosted,
                "work_trace": work_trace if (work_trace["squad"] or work_trace["tools"] or work_trace["vision_images"] or work_trace["memory_saved"]) else None,
            },
        )

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---- Projects & Workspace IDE ----


@router.get("/projects")
def list_projects(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.query(Project).order_by(Project.created_at.desc()).all()
    return [
        {"id": p.id, "name": p.name, "root_path": p.root_path, "is_active": p.is_active, "created_at": p.created_at.isoformat()}
        for p in rows
    ]


@router.post("/projects", status_code=201)
def create_project(body: ProjectCreate, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    if not body.name.strip():
        raise HTTPException(400, "Project name cannot be blank.")
    try:
        resolved = ensure_root_valid(body.root_path, settings)
    except (SecurityError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc)) from exc
    existing = db.query(Project).filter(Project.root_path == str(resolved)).first()
    if existing:
        db.query(Project).update({Project.is_active: False})
        existing.is_active = True
        db.commit()
        return {"id": existing.id, "name": existing.name, "root_path": existing.root_path, "is_active": True}
    db.query(Project).update({Project.is_active: False})
    proj = Project(name=body.name.strip(), root_path=str(resolved), is_active=True)
    db.add(proj)
    db.commit()
    db.refresh(proj)
    return {"id": proj.id, "name": proj.name, "root_path": proj.root_path, "is_active": True}


@router.post("/projects/{project_id}/activate")
def activate_project(project_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    proj = db.query(Project).filter(Project.id == project_id).first()
    if not proj:
        raise HTTPException(404, "Project not found.")
    db.query(Project).update({Project.is_active: False})
    proj.is_active = True
    db.commit()
    return {"id": proj.id, "name": proj.name, "root_path": proj.root_path, "is_active": True}


def _require_active_project(db: Session, settings: Settings | None = None) -> tuple[Project, Path]:
    proj = get_active_project(db)
    if not proj:
        raise HTTPException(400, "No active workspace configured. Add a project folder in Workspace.")
    try:
        root = ensure_root_valid(proj.root_path, settings)
    except (SecurityError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return proj, root


@router.get("/workspace/tree")
def workspace_tree(db: Session = Depends(get_db)) -> dict[str, Any]:
    proj, root = _require_active_project(db)
    return {"project": {"id": proj.id, "name": proj.name, "root_path": proj.root_path}, "entries": list_tree(root)}


@router.get("/workspace/search")
def workspace_search(q: str = Query(min_length=1, max_length=200), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    _proj, root = _require_active_project(db)
    return {"query": q, "matches": search_workspace_text(root, q, settings)}


@router.get("/workspace/file")
def workspace_read_file(path: str = Query(min_length=1, max_length=512), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    _proj, root = _require_active_project(db)
    try:
        return read_workspace_file(root, path, settings)
    except SecurityError as exc:
        raise HTTPException(403, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (ValueError, IsADirectoryError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/workspace/file")
def workspace_write_file(body: FileWriteRequest, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    proj, _root = _require_active_project(db)
    try:
        return write_workspace_file(
            db, proj, body.path, body.content, settings,
            expected_sha256=body.expected_sha256, reason=body.reason,
        )
    except SecurityError as exc:
        raise HTTPException(403, str(exc)) from exc
    except StaleFileError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ValueError, IsADirectoryError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/workspace/revisions")
def workspace_revisions(path: str = Query(default="", max_length=512), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    proj, _root = _require_active_project(db)
    q = db.query(FileRevision).filter(FileRevision.project_id == proj.id)
    if path.strip():
        q = q.filter(FileRevision.relative_path == Path(path).as_posix())
    rows = q.order_by(FileRevision.created_at.desc()).limit(50).all()
    return [
        {
            "id": r.id,
            "path": r.relative_path,
            "sha256_before": r.sha256_before,
            "sha256_after": r.sha256_after,
            "reason": r.reason,
            "has_backup": r.backup_content is not None,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/workspace/git")
def workspace_git(db: Session = Depends(get_db)) -> dict[str, Any]:
    _proj, root = _require_active_project(db)
    return git_workspace_status(root)


# ---- Agents, Tasks & Approvals ----


@router.get("/agents/roles")
def list_agent_roles() -> list[dict[str, Any]]:
    return [
        {
            "id": r.id,
            "label": r.label,
            "tagline": r.tagline,
            "tint_hue": r.tint_hue,
            "allowed_tools": list(r.allowed_tools),
        }
        for r in ROLE_SPECS.values()
    ]


def _serialize_brain_pack(role_id: str, row: RoleBrainPack | None) -> dict[str, Any]:
    spec = ROLE_SPECS[role_id]
    try:
        examples = json.loads(row.examples_json or "[]") if row else []
    except json.JSONDecodeError:
        examples = []
    try:
        lessons = json.loads(row.lessons_json or "[]") if row else []
    except json.JSONDecodeError:
        lessons = []
    return {
        "role": spec.id,
        "label": spec.label,
        "tagline": spec.tagline,
        "tint_hue": spec.tint_hue,
        "custom_instructions": (row.custom_instructions if row else "") or "",
        "examples": examples if isinstance(examples, list) else [],
        "lessons": lessons if isinstance(lessons, list) else [],
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
    }


@router.get("/agents/brain-packs")
def list_brain_packs(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = {r.role: r for r in db.query(RoleBrainPack).all()}
    return [_serialize_brain_pack(rid, rows.get(rid)) for rid in ROLE_SPECS]


@router.put("/agents/brain-packs/{role_id}")
def update_brain_pack(
    role_id: str,
    body: BrainPackPatch,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rid = role_id.upper()
    if rid not in ROLE_SPECS:
        raise HTTPException(404, f"Unknown role: {role_id}")
    row = db.query(RoleBrainPack).filter(RoleBrainPack.role == rid).first()
    if row is None:
        row = RoleBrainPack(role=rid, custom_instructions="", examples_json="[]", lessons_json="[]")
        db.add(row)
    if body.custom_instructions is not None:
        row.custom_instructions = body.custom_instructions.strip()[:2000]
    if body.examples is not None:
        cleaned_ex = [
            {"input": ex.input.strip()[:1000], "output": ex.output.strip()[:1500]}
            for ex in body.examples[:8]
            if ex.input.strip() and ex.output.strip()
        ]
        row.examples_json = json.dumps(cleaned_ex)
    if body.lessons is not None:
        cleaned_ls = [str(x).strip()[:300] for x in body.lessons[:50] if str(x).strip()]
        row.lessons_json = json.dumps(cleaned_ls)
    db.commit()
    db.refresh(row)
    _audit(db, "brain_pack", f"update:{rid}", "ok", {})
    return _serialize_brain_pack(rid, row)


@router.post("/agents/brain-packs/{role_id}/lessons")
def append_brain_pack_lesson(
    role_id: str,
    body: LessonAppendRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rid = role_id.upper()
    if rid not in ROLE_SPECS:
        raise HTTPException(404, f"Unknown role: {role_id}")
    lesson = body.lesson.strip()[:300]
    if not lesson:
        raise HTTPException(400, "Lesson cannot be blank.")
    row = db.query(RoleBrainPack).filter(RoleBrainPack.role == rid).first()
    if row is None:
        row = RoleBrainPack(role=rid, custom_instructions="", examples_json="[]", lessons_json="[]")
        db.add(row)
    try:
        lessons = json.loads(row.lessons_json or "[]")
    except json.JSONDecodeError:
        lessons = []
    if not isinstance(lessons, list):
        lessons = []
    if lesson not in lessons:
        lessons.append(lesson)
    row.lessons_json = json.dumps(lessons[-50:])
    db.commit()
    db.refresh(row)
    _audit(db, "brain_pack", f"teach:{rid}", "ok", {})
    return _serialize_brain_pack(rid, row)


def _serialize_task(t: AgentTask) -> dict[str, Any]:
    return {
        "id": t.id,
        "title": t.title,
        "goal": t.goal,
        "status": t.status,
        "plan": json.loads(t.plan_json or "[]"),
        "proposed_edits": json.loads(t.proposed_edits_json or "[]"),
        "conflicts": json.loads(t.conflicts_json or "[]"),
        "inspected_files": json.loads(t.inspected_files_json or "[]"),
        "repair_attempts": t.repair_attempts,
        "max_repair_attempts": t.max_repair_attempts,
        "outcome_summary": t.outcome_summary,
        "error_message": t.error_message,
        "role_runs": [
            {
                "id": rr.id,
                "role": rr.role,
                "status": rr.status,
                "provider_used": rr.provider_used,
                "model_used": rr.model_used,
                "output": json.loads(rr.output_json or "{}"),
                "error_message": rr.error_message,
                "latency_ms": rr.latency_ms,
            }
            for rr in t.role_runs
        ],
        "created_at": t.created_at.isoformat(),
        "updated_at": t.updated_at.isoformat(),
    }


@router.get("/tasks")
def list_tasks(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.query(AgentTask).order_by(AgentTask.created_at.desc()).limit(50).all()
    return [_serialize_task(t) for t in rows]


@router.get("/tasks/{task_id}")
def get_task(task_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    t = db.query(AgentTask).filter(AgentTask.id == task_id).first()
    if not t:
        raise HTTPException(404, "Task not found.")
    return _serialize_task(t)


@router.post("/tasks", status_code=201)
async def create_and_run_task(
    body: TaskCreateRequest,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    proj = get_active_project(db)
    task = AgentTask(
        project_id=proj.id if proj else None,
        title=body.title.strip(),
        goal=body.goal.strip(),
        status="planning",
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    adapters = build_adapters(settings, _get_provider_overrides(db))
    raw_overrides = _get_pref(db, "role_overrides", {})
    ov_map = {
        k: (str(v[0]), str(v[1]))
        for k, v in raw_overrides.items()
        if isinstance(v, list) and len(v) == 2
    }
    personality = str(_get_pref(db, "default_personality", "signature"))

    task = await run_supervised_task(
        db, settings, adapters, task, proj,
        requested_roles=body.roles,
        context_files=body.context_files,
        personality=personality,
        routing_mode=body.routing_mode,
        role_overrides=ov_map,
        allow_hosted=body.confirm_hosted_transfer,
    )
    return _serialize_task(task)


@router.get("/approvals")
def list_approvals(status: str = Query(default=""), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    q = db.query(Approval)
    if status.strip():
        q = q.filter(Approval.status == status.strip())
    rows = q.order_by(Approval.created_at.desc()).limit(100).all()
    return [
        {
            "id": a.id,
            "kind": a.kind,
            "target_id": a.target_id,
            "summary": a.summary,
            "payload": json.loads(a.payload_json or "{}"),
            "destructive": a.destructive,
            "status": a.status,
            "decided_at": a.decided_at.isoformat() if a.decided_at else None,
            "created_at": a.created_at.isoformat(),
        }
        for a in rows
    ]


@router.post("/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: str,
    body: ApprovalDecisionRequest,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    # Atomically claim pending approval to prevent TOCTOU double-execution
    claimed = db.execute(
        update(Approval)
        .where(Approval.id == approval_id, Approval.status == "pending")
        .values(status="deciding", decided_at=datetime.now(UTC))
    )
    if claimed.rowcount != 1:
        db.rollback()
        existing = db.query(Approval).filter(Approval.id == approval_id).first()
        if not existing:
            raise HTTPException(404, "Approval not found.")
        raise HTTPException(409, f"Approval already resolved ({existing.status}).")
    db.commit()

    approval = db.query(Approval).filter(Approval.id == approval_id).first()
    assert approval is not None

    if body.decision == "reject":
        approval.status = "rejected"
        if approval.kind == "file_edits":
            t = db.query(AgentTask).filter(AgentTask.id == approval.target_id).first()
            if t:
                t.status = "rejected"
                t.outcome_summary = "Proposed edits rejected by user; workspace untouched."
        elif approval.kind == "command":
            run = db.query(CommandRun).filter(CommandRun.id == approval.target_id).first()
            if run:
                run.status = "rejected"
        db.commit()
        return {"id": approval.id, "status": "rejected"}

    # Approve path for file edits: pre-validate ALL edits + fail-closed hash check + rollback on failure
    if approval.kind == "file_edits":
        t = db.query(AgentTask).filter(AgentTask.id == approval.target_id).first()
        if not t or not t.project_id:
            approval.status = "expired"
            db.commit()
            raise HTTPException(400, "Associated task or project missing.")
        if t.status != "awaiting_approval" or json.loads(t.conflicts_json or "[]"):
            approval.status = "expired"
            db.commit()
            raise HTTPException(409, "Task is no longer eligible for edit application (check status/conflicts).")
        proj = db.query(Project).filter(Project.id == t.project_id).first()
        if not proj:
            approval.status = "expired"
            db.commit()
            raise HTTPException(400, "Project not found.")

        edits = [ed for ed in json.loads(t.proposed_edits_json or "[]") if ed.get("valid")]
        # Stage 1: pre-validate every edit's path, hash (fail-closed!), and size BEFORE writing any file
        snapshots: list[tuple[Path, bytes | None, dict[str, Any]]] = []
        try:
            root = ensure_root_valid(proj.root_path, settings)
            for ed in edits:
                expected = ed.get("sha256_before")
                if not isinstance(expected, str):
                    raise SecurityError(f"Missing baseline sha256_before for {ed.get('path')}; refusing blind overwrite.")
                content = ed.get("content")
                if not isinstance(content, str):
                    raise ValueError(f"Invalid non-string content for {ed.get('path')}.")
                target = resolve_safe_workspace_path(root, ed["path"], must_exist=False)
                prev_bytes = target.read_bytes() if target.exists() else None
                cur_sha = sha256_bytes(prev_bytes) if prev_bytes is not None else ""
                if cur_sha != expected:
                    raise StaleFileError(f"Stale edit rejected for {ed['path']}: hash changed on disk.")
                snapshots.append((target, prev_bytes, ed))
        except (StaleFileError, SecurityError, ValueError, FileNotFoundError) as exc:
            approval.status = "expired"
            t.status = "stale_error"
            t.error_message = str(exc)
            t.outcome_summary = f"Apply halted before writing any files: {exc}"
            db.commit()
            raise HTTPException(409, str(exc)) from exc

        # Stage 2: write all edits and roll back written files if a later write errors
        applied: list[str] = []
        written_backups: list[tuple[Path, bytes | None]] = []
        try:
            for target, prev_bytes, ed in snapshots:
                write_workspace_file(
                    db, proj, ed["path"], ed["content"], settings,
                    expected_sha256=ed["sha256_before"],
                    reason=f"agent task {t.id}: {ed.get('rationale', '')}",
                )
                written_backups.append((target, prev_bytes))
                applied.append(ed["path"])
        except Exception as exc:
            for rb_target, rb_prev in reversed(written_backups):
                try:
                    if rb_prev is None:
                        rb_target.unlink(missing_ok=True)
                    else:
                        rb_target.write_bytes(rb_prev)
                except OSError:
                    pass
            approval.status = "expired"
            t.status = "stale_error"
            t.error_message = str(exc)
            t.outcome_summary = f"Apply rolled back due to error: {exc}"
            db.commit()
            raise HTTPException(409, f"Apply failed and rolled back: {exc}") from exc

        approval.status = "approved"
        t.status = "applied"
        t.outcome_summary = f"Applied {len(applied)} approved edit(s) atomically with backup revisions."
        db.commit()
        return {"id": approval.id, "status": "approved", "applied_paths": applied}

    approval.status = "approved"
    db.commit()
    return {"id": approval.id, "status": "approved"}


# ---- Safe Sandbox Runner ----


@router.get("/sandbox/status")
def sandbox_status(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    s = check_sandbox_availability(settings)
    return s.__dict__


@router.get("/sandbox/actions")
def sandbox_actions(settings: Settings = Depends(get_settings)) -> list[dict[str, str]]:
    return [
        {
            "action_key": key,
            "runtime": runtime,
            "label": label,
            "rendered_command": render_approved_command(settings, key),
        }
        for key, (runtime, label, _argv) in ALLOWED_SANDBOX_ACTIONS.items()
    ]


@router.post("/sandbox/request", status_code=201)
def request_sandbox_run(
    body: SandboxRequestBody,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if body.action_key not in ALLOWED_SANDBOX_ACTIONS:
        raise HTTPException(400, f"Action '{body.action_key}' is not in the deterministic sandbox allowlist.")
    proj = get_active_project(db)
    rendered = render_approved_command(settings, body.action_key)
    run = CommandRun(
        project_id=proj.id if proj else None,
        task_id=body.task_id,
        action_key=body.action_key,
        rendered_command=rendered,
        status="awaiting_approval",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    approval = Approval(
        kind="command",
        target_id=run.id,
        summary=f"Run sandboxed action '{body.action_key}'",
        payload_json=json.dumps({"rendered_command": rendered}),
        destructive=False,
        status="pending",
    )
    db.add(approval)
    db.commit()
    return {"run_id": run.id, "approval_id": approval.id, "rendered_command": rendered, "status": run.status}


@router.post("/sandbox/runs/{run_id}/execute")
def execute_sandbox_run(
    run_id: str,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    run = db.query(CommandRun).filter(CommandRun.id == run_id).first()
    if not run:
        raise HTTPException(404, "Command run not found.")
    if run.status != "awaiting_approval":
        raise HTTPException(409, f"Command run already processed ({run.status}).")
    approval = (
        db.query(Approval)
        .filter(Approval.kind == "command", Approval.target_id == run.id, Approval.status == "approved")
        .first()
    )
    if not approval:
        raise HTTPException(403, "Explicit user approval is required before executing any sandbox action.")
    # Verify config/image didn't drift between approval and execution
    current_rendered = render_approved_command(settings, run.action_key)
    if run.rendered_command != current_rendered:
        run.status = "expired"
        approval.status = "expired"
        db.commit()
        raise HTTPException(409, "Sandbox command configuration drifted since approval; request approval again.")
    if not run.project_id:
        raise HTTPException(400, "No active project associated with this command run.")
    proj = db.query(Project).filter(Project.id == run.project_id).first()
    if not proj:
        raise HTTPException(400, "Project not found.")

    # Atomically consume approval so one approval cannot trigger infinite re-executions
    claimed = db.execute(
        update(CommandRun)
        .where(CommandRun.id == run.id, CommandRun.status == "awaiting_approval")
        .values(status="running")
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Command run is already executing or finished.")
    approval.status = "consumed"
    db.commit()

    result = run_sandboxed_action(settings, ensure_root_valid(proj.root_path, settings), run.action_key)
    run.status = result.status
    run.exit_code = result.exit_code
    run.stdout = result.stdout
    run.stderr = result.stderr
    run.timed_out = result.timed_out
    run.duration_ms = result.duration_ms
    db.commit()
    return {
        "id": run.id,
        "status": run.status,
        "exit_code": run.exit_code,
        "stdout": run.stdout,
        "stderr": run.stderr,
        "timed_out": run.timed_out,
        "duration_ms": run.duration_ms,
        "rendered_command": run.rendered_command,
    }


@router.get("/sandbox/runs")
def list_sandbox_runs(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.query(CommandRun).order_by(CommandRun.created_at.desc()).limit(50).all()
    return [
        {
            "id": r.id,
            "action_key": r.action_key,
            "rendered_command": r.rendered_command,
            "status": r.status,
            "exit_code": r.exit_code,
            "stdout": r.stdout,
            "stderr": r.stderr,
            "timed_out": r.timed_out,
            "duration_ms": r.duration_ms,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


# ---- Web Research ----


@router.get("/research")
def list_research(request: Request, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = (
        db.query(ResearchRun)
        .filter(ResearchRun.owner_id == _owner_id(request))
        .order_by(ResearchRun.created_at.desc())
        .limit(30)
        .all()
    )
    return [
        {
            "id": r.id,
            "query": r.query,
            "provider": r.provider,
            "status": r.status,
            "summary": r.summary,
            "error_message": r.error_message,
            "sources": [
                {
                    "id": s.id,
                    "url": s.url,
                    "title": s.title,
                    "excerpt": s.excerpt,
                    "fetched_status": s.fetched_status,
                    "retrieved_at": s.retrieved_at.isoformat(),
                }
                for s in r.sources
            ],
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/research", status_code=201)
async def create_research(
    body: ResearchCreateRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    provider, sources, err = await run_web_research(body.query, settings)
    run = ResearchRun(
        owner_id=_owner_id(request),
        query=body.query.strip(),
        provider=provider,
        status="unconfigured" if provider == "unconfigured" else ("error" if err else "complete"),
        summary="" if err else f"Retrieved {len(sources)} source record(s) via {provider}. Review evidence directly below; no model summary was fabricated.",
        error_message=err,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    for src in sources:
        db.add(
            ResearchSource(
                run_id=run.id,
                url=src.url,
                title=src.title,
                excerpt=src.excerpt,
                fetched_status=src.fetched_status,
            )
        )
    db.commit()
    db.refresh(run)
    return {
        "id": run.id,
        "query": run.query,
        "provider": run.provider,
        "status": run.status,
        "summary": run.summary,
        "error_message": run.error_message,
        "sources": [
            {
                "id": s.id,
                "url": s.url,
                "title": s.title,
                "excerpt": s.excerpt,
                "fetched_status": s.fetched_status,
                "retrieved_at": s.retrieved_at.isoformat(),
            }
            for s in run.sources
        ],
    }


@router.get("/research/{run_id}/export")
def export_research(
    run_id: str,
    request: Request,
    fmt: str = Query(default="md", alias="format", pattern="^(md|pdf)$"),
    db: Session = Depends(get_db),
) -> Response:
    run = (
        db.query(ResearchRun)
        .filter(ResearchRun.id == run_id, ResearchRun.owner_id == _owner_id(request))
        .first()
    )
    if not run:
        raise HTTPException(404, "Research run not found.")
    srcs = [
        {
            "url": s.url,
            "title": s.title,
            "excerpt": s.excerpt,
            "fetched_status": s.fetched_status,
            "retrieved_at": s.retrieved_at.isoformat(),
        }
        for s in run.sources
    ]
    if fmt == "pdf":
        data = export_research_pdf(run.query, run.provider, run.summary, srcs)
        return Response(
            content=data,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="research-{run.id[:8]}.pdf"'},
        )
    md = export_research_markdown(run.query, run.provider, run.summary, srcs)
    return Response(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="research-{run.id[:8]}.md"'},
    )


# ---- Media & Voice ----


@router.get("/media/jobs")
def list_media_jobs(request: Request, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = (
        db.query(MediaJob)
        .filter(MediaJob.owner_id == _owner_id(request))
        .order_by(MediaJob.created_at.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": j.id,
            "kind": j.kind,
            "provider": j.provider,
            "prompt": j.prompt,
            "status": j.status,
            "result_url": j.result_url,
            "error_message": j.error_message,
            "created_at": j.created_at.isoformat(),
        }
        for j in rows
    ]


@router.post("/media/jobs", status_code=201)
def create_media_job(
    body: MediaJobRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    owner = _owner_id(request)
    if body.kind == "image":
        st = get_secret_status("openai", settings)
        if not st.configured:
            job = MediaJob(
                owner_id=owner,
                kind="image", provider="openai", prompt=body.prompt, status="disabled",
                error_message="Image generation is disabled — configure OPENAI_API_KEY in Settings or .env. No fake output generated.",
            )
            db.add(job)
            db.commit()
            db.refresh(job)
            return {"id": job.id, "kind": job.kind, "status": job.status, "error_message": job.error_message}
        job = MediaJob(
            owner_id=owner,
            kind="image", provider="openai", prompt=body.prompt, status="not_implemented",
            error_message="Key is configured, but live image job execution is not yet enabled in this local build.",
        )
    else:
        st = get_secret_status("video_provider", settings)
        configured = bool(settings.video_provider_endpoint.strip() and st.configured)
        job = MediaJob(
            owner_id=owner,
            kind="video", provider="custom_video", prompt=body.prompt,
            status="not_implemented" if configured else "disabled",
            error_message=(
                "Credentials are configured, but live video job execution is not yet enabled in this local build."
                if configured
                else "Video generation is disabled — configure VIDEO_PROVIDER_ENDPOINT and VIDEO_PROVIDER_API_KEY."
            ),
        )
    db.add(job)
    db.commit()
    db.refresh(job)
    return {"id": job.id, "kind": job.kind, "status": job.status, "error_message": job.error_message}


# ---- Integrations & Explicit MCP Registry ----


@router.get("/integrations/status")
def get_integrations_status(settings: Settings = Depends(get_settings)) -> list[dict[str, Any]]:
    return integrations_status(settings)


@router.get("/integrations/github/repo")
async def github_repo(repo: str = Query(min_length=3, max_length=200), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    try:
        return await fetch_github_repo_info(repo, settings)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/mcp/servers")
def list_mcp_servers(settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    env_servers = parse_configured_mcp_descriptors(settings)
    db_servers = db.query(McpServerConfig).order_by(McpServerConfig.created_at.desc()).all()
    for row in db_servers:
        env_servers.append(
            {
                "id": row.id,
                "name": row.name,
                "transport": row.transport,
                "endpoint": row.endpoint,
                "requires_approval": row.requires_approval,
                "auto_launch": False,
                "status": "registered_not_launched",
                "tools": json.loads(row.tools_json or "[]"),
                "last_error": row.last_error,
            }
        )
    return env_servers


@router.post("/mcp/servers", status_code=201)
def register_mcp_server(body: McpRegisterRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    name = body.name.strip()
    endpoint = body.endpoint.strip()
    if not name or not endpoint:
        raise HTTPException(400, "Server name and endpoint cannot be blank.")
    if body.transport == "http":
        try:
            endpoint = validate_remote_provider_url(endpoint, allow_loopback_http=True)
        except SecurityError as exc:
            raise HTTPException(400, str(exc)) from exc
        if re.search(r"(?i)(key|token|secret|password)=", endpoint):
            raise HTTPException(400, "Do not embed secrets in MCP URLs; use .env or OS Credential Manager.")
    elif re.search(r"(?i)(api[_-]?key|token|secret|password)\s*=", endpoint):
        raise HTTPException(400, "Do not embed secrets in stdio MCP descriptors.")
    existing = db.query(McpServerConfig).filter(McpServerConfig.name == name).first()
    if existing:
        raise HTTPException(409, "An MCP server with that name is already registered.")
    row = McpServerConfig(
        name=name,
        transport=body.transport,
        endpoint=endpoint,
        requires_approval=body.requires_approval,
        enabled=False,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "name": row.name,
        "transport": row.transport,
        "endpoint": row.endpoint,
        "requires_approval": row.requires_approval,
        "auto_launch": False,
        "status": "registered_not_launched",
    }


# ---- Persistent Memory & RAG ----


class MemoryCreateRequest(BaseModel):
    content: str = Field(min_length=3, max_length=1500)
    category: str = Field(default="fact", max_length=40)
    tags: list[str] = Field(default_factory=list, max_length=8)


@router.get("/memory")
async def list_memories_route(
    request: Request,
    q: str = Query(default="", max_length=200),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    user_secrets = load_user_secrets_map(db, getattr(request.state, "user_id", None), settings)
    q_emb = None
    if q.strip():
        with use_request_secrets(user_secrets):
            q_emb = await fetch_embedding(q, settings)
    return search_memories(db, _owner_id(request), q, query_embedding=q_emb, limit=12)


@router.post("/memory", status_code=201)
async def create_memory_route(
    body: MemoryCreateRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user_secrets = load_user_secrets_map(db, getattr(request.state, "user_id", None), settings)
    with use_request_secrets(user_secrets):
        emb = await fetch_embedding(body.content, settings)
    try:
        item = store_memory(
            db,
            _owner_id(request),
            body.content,
            category=body.category,
            source="manual",
            tags=body.tags,
            embedding=emb,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "id": item.id,
        "category": item.category,
        "source": item.source,
        "content": item.content,
        "tags": json.loads(item.tags_json or "[]"),
        "has_vector": bool(item.embedding_json),
        "updated_at": item.updated_at.isoformat() if item.updated_at else "",
    }


@router.delete("/memory/{mem_id}")
def delete_memory_route(
    mem_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    row = (
        db.query(MemoryItem)
        .filter(MemoryItem.id == mem_id, MemoryItem.owner_id == _owner_id(request))
        .first()
    )
    if not row:
        raise HTTPException(404, "Memory item not found.")
    db.delete(row)
    db.commit()
    return {"deleted": True}


# ---- Measured Model Benchmark Suite ----


class BenchmarkRunRequest(BaseModel):
    routing_mode: RoutingMode = "all"
    max_models: int = Field(default=8, ge=1, le=12)


class ProbeRunRequest(BaseModel):
    routing_mode: RoutingMode = "all"
    per_provider: int = Field(default=5, ge=1, le=10)
    max_total: int = Field(default=28, ge=1, le=40)
    exclude_keys: list[str] = Field(default_factory=list, max_length=2000)
    blocked_buckets: list[str] = Field(default_factory=list, max_length=100)
    include_live: bool = False
    timeout_s: float | None = Field(default=None, ge=5.0, le=50.0)


@router.get("/models/benchmarks")
def get_model_benchmarks(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return list_benchmarks(db)


@router.post("/models/metrics/reset")
def reset_model_metrics(db: Session = Depends(get_db)) -> dict[str, int]:
    """Clear stale metrics, provider circuit breakers, and bogus infra-error benchmark rows."""
    from app.models.entities import ModelBenchmark, ModelMetric, ProviderHealth

    deleted = db.query(ModelMetric).delete()
    cleared_breakers = db.query(ProviderHealth).delete()
    cleared_infra_bench = (
        db.query(ModelBenchmark)
        .filter((ModelBenchmark.infra_error.is_(True)) | (ModelBenchmark.suite_version < 2))
        .delete(synchronize_session=False)
    )
    db.commit()
    return {
        "cleared": int(deleted),
        "cleared_breakers": int(cleared_breakers),
        "cleared_infra_benchmarks": int(cleared_infra_bench),
    }


@router.post("/models/probe")
async def trigger_model_probe(
    body: ProbeRunRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Fast all-provider liveness sweep (1 ping/provider concurrently; stops fast on 401/402/403/429)."""
    user_secrets = load_user_secrets_map(db, getattr(request.state, "user_id", None), settings)
    adapters = build_adapters(settings, _get_provider_overrides(db))
    discovered: list[ModelInfo] = []
    with use_request_secrets(user_secrets):
        for pid, ad in adapters.items():
            if pid == "ollama" and settings.is_vercel and not settings.ollama_allow_remote:
                continue
            if ad.status().configured:
                models, _ = await _discover_for_provider(ad, force=False, bypass_cache=bool(user_secrets))
                discovered.extend(models)
    raw_ov = _get_pref(db, "role_overrides", {})
    ov_map = sanitize_role_overrides(raw_ov)
    ranked = rank_models_for_role(discovered, "CHAT", db, mode=body.routing_mode, role_override=ov_map.get("CHAT"))
    if not ranked:
        raise HTTPException(503, "No configured models available to probe.")
    db.close()
    with use_request_secrets(user_secrets):
        probe_res = await probe_all_providers(
            ranked,
            adapters,
            get_session_factory(),
            per_provider=body.per_provider,
            max_total=body.max_total,
            exclude_keys=set(body.exclude_keys),
            blocked_buckets=set(body.blocked_buckets),
            include_live=body.include_live,
            timeout_s=body.timeout_s,
        )
    with get_session_factory()() as sdb:
        refreshed = rank_models_for_role(discovered, "CHAT", sdb, mode=body.routing_mode, role_override=ov_map.get("CHAT"))
        probe_res["provider_health"] = provider_health_summary(sdb, refreshed)
    return probe_res


@router.post("/models/benchmarks/run")
async def trigger_model_benchmarks(
    body: BenchmarkRunRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    user_secrets = load_user_secrets_map(db, getattr(request.state, "user_id", None), settings)
    adapters = build_adapters(settings, _get_provider_overrides(db))
    discovered: list[ModelInfo] = []
    with use_request_secrets(user_secrets):
        for pid, ad in adapters.items():
            if pid == "ollama" and settings.is_vercel and not settings.ollama_allow_remote:
                continue
            if ad.status().configured:
                models, _ = await _discover_for_provider(ad, force=False, bypass_cache=bool(user_secrets))
                discovered.extend(models)
    raw_ov = _get_pref(db, "role_overrides", {})
    ov_map = sanitize_role_overrides(raw_ov)
    ranked = rank_models_for_role(discovered, "CHAT", db, mode=body.routing_mode, role_override=ov_map.get("CHAT"))
    pool = [r for r in ranked if not r.is_utility and r.health_state != "dead"] or ranked
    if not pool:
        raise HTTPException(503, "No configured models available to benchmark.")
    db.close()
    with use_request_secrets(user_secrets):
        return await run_benchmark_suite(pool, adapters, get_session_factory(), max_models=body.max_models)


# ---- Cloud Code Sandbox (Fail-Closed) ----


class CloudSandboxRunRequest(BaseModel):
    language: Literal["python", "javascript", "js"] = "python"
    code: str = Field(min_length=1, max_length=16_000)
    confirm_execution: bool = False


@router.get("/sandbox/cloud/status")
def cloud_sandbox_status_route(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    st = get_cloud_sandbox_status(settings)
    return {"configured": st.configured, "provider": st.provider, "reason": st.reason}


@router.post("/sandbox/cloud/run")
async def cloud_sandbox_run_route(
    body: CloudSandboxRunRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if not body.confirm_execution:
        raise HTTPException(400, "Explicit confirm_execution=true is required to run code in a cloud sandbox.")
    return await run_code_in_cloud_sandbox(body.language, body.code, settings)


# ---- Optional Accounts & Encrypted Per-User BYOK Vault ----


class AuthRegisterRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="Creator", min_length=1, max_length=120)


class AuthLoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=1, max_length=128)


@router.get("/auth/status")
def auth_status_route(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    uid = getattr(request.state, "user_id", None)
    user_info = None
    if uid:
        acct = db.query(UserAccount).filter(UserAccount.id == uid).first()
        if acct:
            user_info = {"id": acct.id, "email": acct.email, "display_name": acct.display_name}
    vault_ok, vault_reason = vault_available(settings)
    return {
        "signed_in": bool(user_info),
        "user": user_info,
        "owner_mode": "account" if user_info else ("visitor_cookie" if settings.is_vercel else "local"),
        "byok_vault_available": vault_ok,
        "byok_vault_reason": vault_reason,
    }


@router.post("/auth/register", status_code=201)
def auth_register_route(
    body: AuthRegisterRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(400, "Please enter a valid email address.")
    if db.query(UserAccount).filter(UserAccount.email == email).first():
        raise HTTPException(409, "An account with this email already exists.")
    acct = UserAccount(
        email=email,
        display_name=body.display_name.strip()[:120] or "User",
        password_hash=hash_password(body.password),
    )
    db.add(acct)
    db.commit()
    db.refresh(acct)
    token = sign_session_cookie(acct.id, settings)
    if not token:
        raise HTTPException(503, "Set NEXORA_KEY_SECRET (>= 16 chars) on the server to enable signed sessions.")
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=settings.is_vercel,
        samesite="lax",
        path="/",
        max_age=SESSION_TTL_SECONDS,
    )
    return {"id": acct.id, "email": acct.email, "display_name": acct.display_name}


@router.post("/auth/login")
def auth_login_route(
    body: AuthLoginRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    email = body.email.strip().lower()
    acct = db.query(UserAccount).filter(UserAccount.email == email).first()
    if not acct or not verify_password(body.password, acct.password_hash):
        raise HTTPException(401, "Invalid email or password.")
    token = sign_session_cookie(acct.id, settings)
    if not token:
        raise HTTPException(503, "Set NEXORA_KEY_SECRET (>= 16 chars) on the server to enable signed sessions.")
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=settings.is_vercel,
        samesite="lax",
        path="/",
        max_age=SESSION_TTL_SECONDS,
    )
    return {"id": acct.id, "email": acct.email, "display_name": acct.display_name}


@router.post("/auth/logout")
def auth_logout_route(response: Response) -> dict[str, bool]:
    response.delete_cookie(key=AUTH_COOKIE_NAME, path="/")
    return {"signed_out": True}


@router.get("/auth/secrets")
def list_user_secrets_route(request: Request, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    uid = getattr(request.state, "user_id", None)
    if not uid:
        raise HTTPException(401, "Sign in to view your saved BYOK slots.")
    rows = db.query(UserSecret).filter(UserSecret.user_id == uid).all()
    return [{"slot": r.slot, "configured": True, "updated_at": r.updated_at.isoformat()} for r in rows]


@router.put("/auth/secrets/{slot}")
def save_user_secret_route(
    slot: str,
    body: SecretWriteRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    uid = getattr(request.state, "user_id", None)
    if not uid:
        raise HTTPException(401, "Sign in to save encrypted per-user API keys.")
    if slot not in SECRET_ENV_MAP:
        raise HTTPException(400, f"Unknown provider secret slot: {slot}")
    ok, reason = vault_available(settings)
    if not ok:
        raise HTTPException(503, reason)
    ct = encrypt_user_secret(body.value.strip(), settings)
    row = db.query(UserSecret).filter(UserSecret.user_id == uid, UserSecret.slot == slot).first()
    if row:
        row.ciphertext = ct
    else:
        db.add(UserSecret(user_id=uid, slot=slot, ciphertext=ct))
    db.commit()
    return {"slot": slot, "stored": True, "encryption": "fernet_aead"}


@router.delete("/auth/secrets/{slot}")
def delete_user_secret_route(
    slot: str,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    uid = getattr(request.state, "user_id", None)
    if not uid:
        raise HTTPException(401, "Sign in to manage your saved BYOK keys.")
    row = db.query(UserSecret).filter(UserSecret.user_id == uid, UserSecret.slot == slot).first()
    if row:
        db.delete(row)
        db.commit()
    return {"deleted": True}


# ---- Local Data Export & Purge ----


@router.get("/data/export")
def export_local_data(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Export non-secret data scoped strictly to the current browser/owner (never contains API keys)."""
    owner = _owner_id(request)
    convs = db.query(Conversation).filter(Conversation.owner_id == owner).all()
    return {
        "exported_at": datetime.now(UTC).isoformat(),
        "conversations": [
            {
                "id": c.id,
                "title": c.title,
                "personality": c.personality,
                "provider": c.provider,
                "model": c.model,
                "messages": [
                    {"role": m.role, "content": m.content, "provider_used": m.provider_used, "model_used": m.model_used, "status": m.status}
                    for m in c.messages
                ],
            }
            for c in convs
        ],
        "preferences": get_preferences(db, settings),
        "research_count": db.query(ResearchRun).filter(ResearchRun.owner_id == owner).count(),
        "tasks_count": db.query(AgentTask).count(),
    }


@router.delete("/data/conversations")
def purge_conversations(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    owner = _owner_id(request)
    count = db.query(Conversation).filter(Conversation.owner_id == owner).count()
    db.query(Conversation).filter(Conversation.owner_id == owner).delete(synchronize_session=False)
    db.commit()
    _audit(db, "privacy", "purge_conversations", "ok", {"deleted": count})
    return {"deleted_conversations": count}
