from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.logging import redact_string
from app.integrations.providers import ModelInfo
from app.models.entities import ModelBenchmark, ModelMetric, ProviderHealth

RoutingRole = Literal[
    "CHAT",
    "ARCHITECT",
    "DEVELOPER",
    "DEBUGGER",
    "RESEARCHER",
    "SECURITY",
    "TESTER",
    "DESIGNER",
    "DOCUMENTATION",
]

ALL_ROUTING_ROLES: tuple[RoutingRole, ...] = (
    "CHAT",
    "ARCHITECT",
    "DEVELOPER",
    "DEBUGGER",
    "RESEARCHER",
    "SECURITY",
    "TESTER",
    "DESIGNER",
    "DOCUMENTATION",
)

RoutingMode = Literal["all", "free_only", "local_only"]
HealthState = Literal["live", "unverified", "cooldown", "dead"]

_ROLE_WEIGHTS: dict[RoutingRole, dict[str, float]] = {
    "CHAT": {"ctx": 0.6, "tools": 0.6, "vision": 0.4, "speed": 1.4, "free": 1.0},
    "ARCHITECT": {"ctx": 1.2, "tools": 0.8, "vision": 0.2, "speed": 0.5, "free": 0.6},
    "DEVELOPER": {"ctx": 0.9, "tools": 1.2, "vision": 0.2, "speed": 0.8, "free": 0.6},
    "DEBUGGER": {"ctx": 1.0, "tools": 1.0, "vision": 0.2, "speed": 0.8, "free": 0.6},
    "RESEARCHER": {"ctx": 1.2, "tools": 0.8, "vision": 0.3, "speed": 0.7, "free": 0.7},
    "SECURITY": {"ctx": 0.9, "tools": 0.9, "vision": 0.2, "speed": 0.5, "free": 0.5},
    "TESTER": {"ctx": 0.8, "tools": 1.0, "vision": 0.2, "speed": 0.8, "free": 0.7},
    "DESIGNER": {"ctx": 0.6, "tools": 0.5, "vision": 1.5, "speed": 0.9, "free": 0.7},
    "DOCUMENTATION": {"ctx": 1.0, "tools": 0.4, "vision": 0.3, "speed": 1.1, "free": 0.9},
}

_NON_CHAT_UTILITY_TOKENS = (
    "tts",
    "whisper",
    "transcribe",
    "diarize",
    "realtime",
    "gpt-live",
    "audio",
    "dall-e",
    "gpt-image",
    "-image",
    "sora",
    "imagen",
    "veo",
    "lyria",
    "nano-banana",
    "moderation",
    "embedding",
    "embed-",
    "bge-",
    "rerank",
    "davinci",
    "babbage",
    "curie",
    "text-search",
    "text-similarity",
    "aqa",
    "computer-use",
    "robotics",
    "search-api",
    "native-audio",
)

# Regexes accept hyphenated AND hyphenless IDs (e.g. deepseekv4-pro, qwen38-27b, glm5.3, gemma4)
_GPT_VER_RE = re.compile(r"\bgpt-?(\d+)(?:\.(\d+))?\b")
_GEMINI_VER_RE = re.compile(r"\bgemini-?(\d+)(?:\.(\d+))?\b")
_CLAUDE_VER_RE = re.compile(r"\bclaude-(?:(opus|sonnet|haiku)-)?(\d+)(?:[.-](\d+))?\b")
_GROK_VER_RE = re.compile(r"\bgrok-?(\d+)(?:\.(\d+))?\b")
_DEEPSEEK_VER_RE = re.compile(r"\bdeepseek[-_]?v?(\d+)(?:\.(\d+))?\b")
_QWEN_VER_RE = re.compile(r"\bqwen[-_]?(\d)(\d)?(?:\.(\d+))?(?:[-_]?(\d+)b)?\b")
_GLM_VER_RE = re.compile(r"\bglm[-_]?(\d+)(?:\.(\d+))?\b")
_GEMMA_VER_RE = re.compile(r"\bgemma[-_]?(\d+)(?:[-_](\d+)b)?\b")
_DATED_SNAPSHOT_RE = re.compile(r"-\d{4}-\d{2}-\d{2}\b|-\d{4}\b")
_PARAM_SCALE_RE = re.compile(r"(?:^|[-_/.])(\d{2,4})b(?=$|[-_/.])", re.IGNORECASE)

_COLD_START_VERIFIED_NVIDIA = frozenset(
    {
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "poolside/laguna-xs-2.1",
        "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "qwen/qwen4-35b-a3b",
        "thinkingmachines/inkling-2-small",
        "thinkingmachines/inkling-2-mini",
        "nvidia/nemotron-3-ultra-550b-a55b",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
    }
)
_COLD_START_UNRESPONSIVE_NVIDIA = frozenset(
    {
        "minimaxai/minimax-m3.1-flash",
        "nvidia/nemotron-3.5-bolt-e4b",
        "z-ai/glm-5.3-flash",
        "moonshotai/kimi-k3.1-pro",
        "stepfun-ai/step-5-preview",
        "google/gemma-3-12b-it",
        "google/gemma-3-4b-it",
        "nvidia/cosmos-reason2-8b",
    }
)

_DEAD_ERROR_KINDS = frozenset(
    {"not_found_404", "auth_401", "billing_402", "forbidden_403", "not_enabled_400"}
)
_PER_MODEL_429_PROVIDERS = frozenset({"gemini", "gemini_cloud", "openai", "nvidia", "groq"})
_PROVIDER_TRIP_KINDS = frozenset({"auth_401", "billing_402", "forbidden_403", "quota_429"})


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def is_free_model(model: ModelInfo) -> bool:
    low = model.id.lower()
    if model.is_free is True or model.local:
        return True
    return low.startswith("free/") or low.endswith(":free")


def model_tier_for_id(provider: str, model_id: str) -> str:
    """Split mixed gateways (APInex, OpenRouter) so paid 429s never block working free/* models."""
    if provider in {"apinex", "openrouter"}:
        low = model_id.lower()
        return "free" if (low.startswith("free/") or low.endswith(":free")) else "paid"
    return "default"


def is_reasoning_model(model_id: str) -> bool:
    low = model_id.lower()
    return any(
        tok in low
        for tok in (
            "gpt-oss",
            "gpt-5",
            "gpt-6",
            "o1",
            "o3",
            "o4",
            "qwen3",
            "qwen38",
            "qwen4",
            "deepseek-r1",
            "deepseekr1",
            "deepseek-v4",
            "deepseekv4",
            "gemini-4",
            "gemini-3",
            "flash-latest",
            "gemma-4",
            "glm-5",
            "glm5",
            "kimi-k3",
            "step-5",
            "minimax-m3",
            "bolt",
            "inkling",
            "r1-distill",
            "-reasoning",
            "opus",
        )
    )


def compute_env_fingerprint(providers_configured: list[str]) -> str:
    joined = ",".join(sorted(set(providers_configured)))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]


def classify_error_kind(
    error_message: str | None,
    *,
    status_code: int | None = None,
    consecutive_failures: int = 1,
) -> tuple[str, int | None, int]:
    """Classify HTTP/stream error into (error_kind, http_status, cooldown_seconds)."""
    msg = (error_message or "").lower()
    code = status_code
    if code is None:
        m = re.search(r"\bhttp\s*(\d{3})\b", msg)
        if m:
            code = int(m.group(1))

    if code == 404 or "not found" in msg or "model_not_found" in msg or "does not exist" in msg:
        return "not_found_404", 404, 86400
    if "provisioned throughput" in msg or "not enabled for your" in msg:
        return "not_enabled_400", 400, 86400
    if code == 401 or "unauthorized" in msg or "invalid api key" in msg or "authentication" in msg:
        return "auth_401", 401, 21600
    if code == 403 or "denied access" in msg or "forbidden" in msg:
        return "forbidden_403", 403, 21600
    if code == 429 or "rate limit" in msg or "too many requests" in msg:
        cd = 300 if consecutive_failures <= 1 else (900 if consecutive_failures == 2 else 3600)
        return "quota_429", 429, cd
    if code == 402 or "insufficient_quota" in msg or "billing" in msg or "payment required" in msg:
        return "billing_402", 402, 21600
    if "timeouterror" in msg or "timeout" in msg or "timed out" in msg or "readtimeout" in msg:
        return "timeout", code, 120 if consecutive_failures <= 1 else 600
    if "empty response" in msg or "no answer text" in msg or "exhausted max_tokens" in msg:
        return "empty", code, 180
    if code is not None and 500 <= code < 600:
        return "server_5xx", code, 120 if consecutive_failures <= 1 else 600
    return "error", code, 180


def error_kind_label(kind: str | None) -> str:
    labels = {
        "quota_429": "HTTP 429 Limit",
        "auth_401": "HTTP 401 Key",
        "billing_402": "HTTP 402 Credits",
        "forbidden_403": "HTTP 403 Denied",
        "not_found_404": "HTTP 404 Missing",
        "not_enabled_400": "HTTP 400 Disabled",
        "timeout": "Timeout",
        "empty": "Empty Reply",
        "server_5xx": "Server 5xx",
        "error": "Error",
    }
    return labels.get(kind or "", "")


def _compute_capability_prior(model_id: str, role: RoutingRole) -> tuple[float, str, bool]:
    """
    Normalized 0..40 intrinsic capability prior across all major families.
    Every family shares the exact same 40-point ceiling so no provider runs away uncalibrated.
    """
    low = model_id.lower()
    if any(tok in low for tok in _NON_CHAT_UTILITY_TOKENS) or low.endswith("-ada"):
        return 0.0, "non-chat utility model", True

    cap = 14.0
    label = "general chat tier"

    # 1. OpenAI GPT (normalized: GPT-6.3 astra ~40, 6.2 sol ~37, 5.5 pro ~34, 4.1 ~26)
    gm = _GPT_VER_RE.search(low)
    if gm and "gpt-oss" not in low:
        maj = int(gm.group(1))
        mn = int(gm.group(2) or 0)
        cap = 14.0 + min(22.0, (maj - 3.0) * 6.8 + mn * 1.1)
        if "-pro" in low or "-astra" in low:
            cap += 3.6
            label = f"GPT-{maj}.{mn} flagship" if mn else f"GPT-{maj} flagship"
        elif "codex" in low:
            cap += 4.2 if role in {"DEVELOPER", "DEBUGGER", "ARCHITECT", "SECURITY", "TESTER"} else 2.2
            label = f"GPT-{maj}.{mn} coding" if mn else f"GPT-{maj} coding"
        elif "-sol" in low or "-terra" in low:
            cap += 1.9
            label = f"GPT-{maj}.{mn} high tier" if mn else f"GPT-{maj} high tier"
        elif "-luna" in low:
            cap += 0.6
            label = f"GPT-{maj}.{mn} balanced" if mn else f"GPT-{maj} balanced"
        elif "-mini" in low:
            cap -= 3.2
            label = f"GPT-{maj}.{mn} mini" if mn else f"GPT-{maj} mini"
        elif "-nano" in low:
            cap -= 6.5
            label = f"GPT-{maj}.{mn} nano" if mn else f"GPT-{maj} nano"
        else:
            label = f"GPT-{maj}.{mn} core" if mn else f"GPT-{maj} core"
        if "-healthcare" in low:
            cap -= 9.0
            label += " (domain)"

    # 2. OpenAI o-series reasoning
    elif re.search(r"\bo([1-9])(?:-|$)", low):
        om = re.search(r"\bo([1-9])(?:-|$)", low)
        ogen = int(om.group(1)) if om else 1
        cap = 22.0 + ogen * 3.0 + (2.5 if "-pro" in low else -2.5 if "-mini" in low else 0.0)
        label = f"o{ogen} reasoning"

    # 3. Google Gemini (normalized: Gemini-4 neon/carbon/argon ~39.5, 4 helium/hydrogen ~37, 3.1 flash ~31)
    elif _GEMINI_VER_RE.search(low):
        em = _GEMINI_VER_RE.search(low)
        maj = int(em.group(1)) if em else 2
        mn = int(em.group(2) or 0)
        cap = 14.0 + min(22.0, (maj - 1.5) * 8.2 + mn * 1.1)
        if any(t in low for t in ("-pro", "neon", "carbon", "argon")):
            cap += 3.5
            label = f"Gemini-{maj}.{mn} flagship" if mn else f"Gemini-{maj} flagship"
        elif any(t in low for t in ("helium", "hydrogen")):
            cap += 2.1
            label = f"Gemini-{maj} high tier"
        elif "-flash-lite" in low or low.endswith("-lite"):
            cap -= 4.2
            label = f"Gemini-{maj}.{mn} lite" if mn else f"Gemini-{maj} lite"
        elif "-flash" in low:
            cap += 1.2 if role == "CHAT" else 0.5
            label = f"Gemini-{maj}.{mn} flash" if mn else f"Gemini-{maj} flash"
        elif "omni" in low:
            cap += 0.8
            label = "Gemini omni"
        else:
            label = f"Gemini-{maj}.{mn}" if mn else f"Gemini-{maj}"
    elif "gemini-pro-latest" in low:
        cap, label = 31.0, "Gemini Pro alias"
    elif "gemini-flash-latest" in low:
        cap, label = 26.5, "Gemini Flash alias"
    elif "gemini-flash-lite-latest" in low:
        cap, label = 20.0, "Gemini Flash-Lite"
    elif "gemini-helium" in low:
        cap, label = 34.5, "Gemini Helium"

    # 4. Anthropic Claude (normalized strictly onto 0..40 ceiling!)
    elif _CLAUDE_VER_RE.search(low):
        cm = _CLAUDE_VER_RE.search(low)
        tier = (cm.group(1) or "") if cm else ""
        maj = int(cm.group(2)) if cm else 3
        mn = int(cm.group(3) or 0)
        cap = 18.0 + min(17.5, (maj - 3) * 6.5 + mn * 0.9)
        if "opus" in low or tier == "opus":
            cap += 4.5
            label = f"Claude-{maj}.{mn} Opus" if mn else f"Claude-{maj} Opus"
        elif "sonnet" in low or tier == "sonnet":
            cap += 2.6
            label = f"Claude-{maj}.{mn} Sonnet" if mn else f"Claude-{maj} Sonnet"
        elif "haiku" in low or tier == "haiku":
            cap -= 2.0
            label = f"Claude-{maj}.{mn} Haiku" if mn else f"Claude-{maj} Haiku"
        else:
            label = f"Claude-{maj}"

    # 5. xAI Grok (normalized: Grok-4.7 ~38.5)
    elif _GROK_VER_RE.search(low):
        km = _GROK_VER_RE.search(low)
        maj = int(km.group(1)) if km else 2
        mn = int(km.group(2) or 0)
        cap = 16.0 + min(21.5, (maj - 1) * 6.2 + mn * 0.9)
        if "-mini" in low or "-fast" in low:
            cap -= 2.2
        label = f"Grok-{maj}.{mn}" if mn else f"Grok-{maj}"

    # 6. DeepSeek (handles deepseekv4-pro, deepseekv4.1-flash-1017, deepseek-v3, deepseek-r1, deepseek-flash)
    elif "deepseekr1" in low or "deepseek-r1" in low:
        cap, label = 33.5, "DeepSeek-R1 reasoning"
    elif "deepseek-flash" in low:
        cap, label = 29.5, "DeepSeek Flash"
    elif _DEEPSEEK_VER_RE.search(low):
        dm = _DEEPSEEK_VER_RE.search(low)
        maj = int(dm.group(1)) if dm else 3
        mn = int(dm.group(2) or 0)
        cap = 22.0 + min(13.0, (maj - 2) * 5.2 + mn * 1.0)
        if "-pro" in low:
            cap += 3.0
            label = f"DeepSeek-V{maj} Pro"
        elif "flash" in low:
            cap -= 2.8 if role != "CHAT" else 1.2
            label = f"DeepSeek-V{maj}.{mn} Flash" if mn else f"DeepSeek-V{maj} Flash"
        else:
            label = f"DeepSeek-V{maj}.{mn}" if mn else f"DeepSeek-V{maj}"

    # 7. Open-weights flagships & hyphenless Sarvam / Groq / NVIDIA IDs
    elif "nemotron-3-ultra-550b" in low:
        cap, label = 35.5, "550B Ultra flagship"
    elif "kimi-k3.1-pro" in low:
        cap, label = 34.5, "Kimi Pro flagship"
    elif "gpt-oss-120b" in low:
        cap, label = 34.0, "GPT-OSS 120B reasoning"
    elif "nemotron-3.5-super" in low:
        cap, label = 32.5, "120B Super flagship"
    elif "sarvam-105b-conversations" in low:
        cap, label = 30.0, "Sarvam 105B dialogue"
    elif "sarvam-105b" in low:
        cap, label = 33.0, "Sarvam 105B flagship"
    elif "llama-3.3-70b" in low or "llama-4-maverick" in low:
        cap, label = 29.5, "Llama flagship"
    elif _QWEN_VER_RE.search(low):
        qm = _QWEN_VER_RE.search(low)
        maj = int(qm.group(1))
        mn = int(qm.group(2)) if qm.group(2) else int(qm.group(3) or 0)
        pb = int(qm.group(4)) if qm.group(4) else 0
        cap = 22.0 + min(10.0, (maj - 2) * 3.8 + mn * 0.45)
        if pb >= 100:
            cap += 3.0
        elif pb >= 27:
            cap += 1.4
        label = f"Qwen-{maj}.{mn} {pb}B".strip() if mn else f"Qwen-{maj} {pb}B".strip()
    elif _GLM_VER_RE.search(low):
        glm = _GLM_VER_RE.search(low)
        maj = int(glm.group(1))
        mn = int(glm.group(2) or 0)
        cap = 20.0 + min(11.0, (maj - 3) * 3.5 + mn * 0.8)
        if "flash" in low:
            cap -= 2.4
            label = f"GLM-{maj}.{mn} Flash"
        else:
            label = f"GLM-{maj}.{mn}"
    elif _GEMMA_VER_RE.search(low):
        gm2 = _GEMMA_VER_RE.search(low)
        maj = int(gm2.group(1))
        pb = int(gm2.group(2)) if gm2.group(2) else 0
        cap = 16.0 + min(11.0, (maj - 2) * 4.5)
        if pb >= 26:
            cap += 2.2
        elif 0 < pb <= 5:
            cap -= 3.5
        label = f"Gemma-{maj} {pb}B".strip() if pb else f"Gemma-{maj}"
    elif "gpt-oss-20b" in low:
        cap, label = 26.5, "GPT-OSS 20B fast"
    elif "nemotron-3.5-lightning" in low:
        cap, label = 27.5, "30B Lightning"
    elif "llama-4-scout" in low or "llama-3.1-70b" in low:
        cap, label = 27.5, "Llama 70B"
    elif "step-5" in low:
        cap, label = 25.0, "Step-5 preview"
    elif "nemotron-3-nano-omni" in low:
        cap, label = 24.5, "30B reasoning omni"
    elif "minimax-m3.1" in low:
        cap, label = 23.0, "MiniMax flash"
    elif "inkling-2-small" in low:
        cap, label = 22.0, "Inkling small"
    elif "inkling-2-mini" in low:
        cap, label = 19.5, "Inkling mini"
    elif "poolside/laguna" in low:
        cap, label = 21.5, "Laguna coding"
    elif "nemotron-3.5-bolt" in low:
        cap, label = 16.5, "compact bolt"
    elif "cosmos-reason" in low:
        cap, label = 15.5, "compact 8B reasoner"
    elif "chat-latest" in low:
        cap, label = 27.0, "latest chat alias"
    elif "antigravity-preview" in low:
        cap, label = 28.0, "agentic preview"
    elif "allam-2-7b" in low:
        cap, label = 14.0, "compact 7B"
    elif "sarvam-prism" in low or "clef" in low:
        cap, label = 18.0, "Sarvam specialist"

    # Keep clean canonical aliases neatly above dated snapshots & previews
    if _DATED_SNAPSHOT_RE.search(low) or "-preview" in low or "-exp" in low or "-customtools" in low:
        cap -= 1.2
        if label:
            label += " · preview"

    return round(max(2.0, min(40.0, cap)), 2), label, False


@dataclass
class RankedModel:
    provider: str
    id: str
    display_name: str
    local: bool
    is_free: bool | None
    context_length: int | None
    supports_tools: bool | None
    supports_vision: bool | None
    input_price_per_m: float | None
    output_price_per_m: float | None
    capabilities_known: bool
    rank: int
    heuristic_score: float
    reasons: list[str] = field(default_factory=list)
    observed_runs: int = 0
    success_rate: float | None = None
    avg_latency_ms: float | None = None
    health_state: HealthState = "unverified"
    cooldown_until: str | None = None
    last_error_kind: str | None = None
    tier: str = "default"
    ttft_ms: float | None = None
    tps: float | None = None
    eval_score_pct: float | None = None
    eval_infra_error: bool = False
    is_utility: bool = False
    strength_rank: int = 0
    strength_score: float = 0.0
    score_breakdown: dict[str, float] = field(default_factory=dict)


def _load_metrics(db: Session) -> dict[tuple[str, str], ModelMetric]:
    return {(m.provider, m.model): m for m in db.query(ModelMetric).all()}


def _load_benchmarks(db: Session) -> dict[tuple[str, str], ModelBenchmark]:
    return {(b.provider, b.model): b for b in db.query(ModelBenchmark).all()}


def _load_provider_health(db: Session) -> dict[tuple[str, str], ProviderHealth]:
    return {(p.provider, p.tier): p for p in db.query(ProviderHealth).all()}


def is_provider_tier_in_cooldown(
    db: Session,
    provider: str,
    tier: str = "default",
    *,
    now: datetime | None = None,
) -> tuple[bool, str | None, datetime | None]:
    ref = now or _utcnow()
    row = (
        db.query(ProviderHealth)
        .filter(ProviderHealth.provider == provider, ProviderHealth.tier == tier)
        .first()
    )
    if not row or row.cooldown_until is None:
        return False, None, None
    cd = _as_utc(row.cooldown_until)
    if cd and cd > ref:
        return True, row.last_error_kind, cd
    return False, None, None


def record_provider_outcome(
    db: Session,
    provider: str,
    tier: str,
    *,
    success: bool,
    error_kind: str | None = None,
    error_message: str | None = None,
    env_fingerprint: str | None = None,
) -> None:
    """Update provider/tier circuit breaker: trip fast on 401/402/403 or 2× quota 429."""
    now = _utcnow()
    safe_msg = redact_string(error_message)[:240] if error_message else None
    for _attempt in range(2):
        row = (
            db.query(ProviderHealth)
            .filter(ProviderHealth.provider == provider, ProviderHealth.tier == tier)
            .first()
        )
        if row is None:
            row = ProviderHealth(provider=provider, tier=tier, consecutive_quota_errors=0)
            db.add(row)
        if env_fingerprint:
            row.env_fingerprint = env_fingerprint
        if success:
            row.consecutive_quota_errors = 0
            row.cooldown_until = None
            row.last_error_kind = None
            row.last_error_message = None
        elif error_kind in _PROVIDER_TRIP_KINDS:
            # Per-model 429 providers (Gemini/OpenAI/NVIDIA/Groq) must NOT trip a global breaker on 429!
            if error_kind == "quota_429" and provider in _PER_MODEL_429_PROVIDERS:
                return
            row.consecutive_quota_errors += 1
            row.last_error_kind = error_kind
            row.last_error_message = safe_msg
            if error_kind in {"auth_401", "forbidden_403"}:
                row.cooldown_until = now + timedelta(minutes=60)
            elif error_kind == "billing_402":
                # Require 2 hits on Sarvam so one billed ID doesn't hide non-billed models
                if provider != "sarvam" or row.consecutive_quota_errors >= 2:
                    row.cooldown_until = now + timedelta(minutes=60)
            elif row.consecutive_quota_errors >= 2:
                # 2× quota 429 trips non-per-model gateway breaker (5m -> 15m -> 60m)
                mins = 5 if row.consecutive_quota_errors == 2 else (15 if row.consecutive_quota_errors == 3 else 60)
                row.cooldown_until = now + timedelta(minutes=mins)
        try:
            db.commit()
            return
        except IntegrityError:
            db.rollback()


def record_model_outcome(
    db: Session,
    provider: str,
    model: str,
    *,
    success: bool,
    latency_ms: int | None = None,
    ttft_ms: int | None = None,
    tps: float | None = None,
    error_message: str | None = None,
    status_code: int | None = None,
    is_probe: bool = False,
) -> str | None:
    """
    Record real model outcome cleanly:
    - Successes mark model LIVE, reset consecutive_failures, update EWMA + clean 200-OK latency.
    - Failures NEVER pollute latency with 66ms 429 errors; classify into COOLDOWN vs DEAD + timer.
    Returns classified error_kind on failure (or None on success).
    """
    now = _utcnow()
    safe_err = redact_string(error_message)[:280] if error_message else None
    tier = model_tier_for_id(provider, model)
    err_kind: str | None = None

    for _attempt in range(2):
        row = (
            db.query(ModelMetric)
            .filter(ModelMetric.provider == provider, ModelMetric.model == model)
            .first()
        )
        if row is None:
            row = ModelMetric(
                provider=provider,
                model=model,
                success_count=0,
                error_count=0,
                consecutive_failures=0,
                health_state="unverified",
            )
            db.add(row)
        if is_probe:
            row.last_probed_at = now
        if success:
            row.success_count += 1
            row.consecutive_failures = 0
            row.health_state = "live"
            row.cooldown_until = None
            row.last_error = None
            row.last_error_kind = None
            row.last_http_status = 200
            prev_ewma = row.success_ewma if row.success_ewma is not None else 0.85
            row.success_ewma = round(prev_ewma * 0.7 + 1.0 * 0.3, 4)
            # Only blend real 200 OK latencies — never 429s!
            if latency_ms is not None and latency_ms > 0:
                if row.avg_latency_ms is None:
                    row.avg_latency_ms = float(latency_ms)
                else:
                    row.avg_latency_ms = round(row.avg_latency_ms * 0.7 + float(latency_ms) * 0.3, 1)
            if ttft_ms is not None and ttft_ms > 0:
                row.ttft_ms_ewma = (
                    float(ttft_ms)
                    if row.ttft_ms_ewma is None
                    else round(row.ttft_ms_ewma * 0.65 + float(ttft_ms) * 0.35, 1)
                )
            if tps is not None and tps > 0:
                row.tps_ewma = (
                    float(tps)
                    if row.tps_ewma is None
                    else round(row.tps_ewma * 0.65 + float(tps) * 0.35, 1)
                )
        else:
            row.error_count += 1
            row.consecutive_failures += 1
            err_kind, http_code, cd_sec = classify_error_kind(
                safe_err,
                status_code=status_code,
                consecutive_failures=row.consecutive_failures,
            )
            row.last_error = safe_err
            row.last_error_kind = err_kind
            row.last_http_status = http_code
            row.cooldown_until = now + timedelta(seconds=cd_sec)
            row.health_state = "dead" if err_kind in _DEAD_ERROR_KINDS else "cooldown"
            prev_ewma = row.success_ewma if row.success_ewma is not None else 0.5
            row.success_ewma = round(prev_ewma * 0.7, 4)
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()

    record_provider_outcome(
        db,
        provider,
        tier,
        success=success,
        error_kind=err_kind,
        error_message=safe_err,
    )
    return err_kind


def effective_health_state(
    metric: ModelMetric | None,
    prov_health: ProviderHealth | None,
    *,
    now: datetime | None = None,
) -> tuple[HealthState, str | None, str | None]:
    """
    Resolve effective live state right now:
    - An already-proven LIVE model is NEVER masked by a sibling's 429/provider cooldown!
    - Expired cooldowns automatically recover back to unverified so top models retry.
    """
    ref = now or _utcnow()
    if metric is not None:
        cd = _as_utc(metric.cooldown_until)
        st = (metric.health_state or "unverified").lower()
        if st == "live" or (metric.success_count > 0 and st not in {"dead", "cooldown"}):
            return "live", None, None
        if st == "dead":
            if cd and cd <= ref:
                return "unverified", None, metric.last_error_kind
            return "dead", cd.isoformat() if cd else None, metric.last_error_kind
        if st == "cooldown":
            if cd and cd <= ref:
                return "unverified", None, metric.last_error_kind
            return "cooldown", cd.isoformat() if cd else None, metric.last_error_kind
    if prov_health is not None and prov_health.cooldown_until is not None:
        pcd = _as_utc(prov_health.cooldown_until)
        if pcd and pcd > ref:
            return "cooldown", pcd.isoformat(), prov_health.last_error_kind
    return "unverified", None, None


def _model_param_billions(model_id: str) -> int:
    matches = [int(m.group(1)) for m in _PARAM_SCALE_RE.finditer(model_id)]
    return max(matches) if matches else 0


def rank_models_for_role(
    models: list[ModelInfo],
    role: RoutingRole,
    db: Session,
    *,
    mode: RoutingMode = "all",
    role_override: tuple[str, str] | None = None,
) -> list[RankedModel]:
    """
    NEXORA Ranker v2 — Normalized 0..100 score + strict 4-tier availability ordering:
      Tier 0: Pinned by user
      Tier 1: LIVE (verified replying right now)
      Tier 2: UNVERIFIED (listed by /models, not yet probed or cooldown expired)
      Tier 3: COOLDOWN (429/timeout/provider breaker — auto-recovers after timer)
      Tier 4: DEAD (401/402/403/404 or non-chat utility)
    Score (0..100) = Capability (0..40) + Eval Quality (0..35) + Health/Speed (0..15) + Fit (0..10).
    """
    now = _utcnow()
    metrics = _load_metrics(db)
    benchmarks = _load_benchmarks(db)
    prov_health_map = _load_provider_health(db)
    w = _ROLE_WEIGHTS.get(role, _ROLE_WEIGHTS["CHAT"])
    scored: list[RankedModel] = []

    for m in models:
        free_flag = is_free_model(m)
        if mode == "local_only" and not m.local:
            continue
        if mode == "free_only" and not free_flag:
            continue

        tier = model_tier_for_id(m.provider, m.id)
        metric = metrics.get((m.provider, m.id))
        prov_h = prov_health_map.get((m.provider, tier))
        bench = benchmarks.get((m.provider, m.id))
        reasons: list[str] = []

        cap_score, cap_label, is_utility = _compute_capability_prior(m.id, role)
        if cap_label:
            reasons.append(cap_label)

        h_state, cd_iso, err_kind = effective_health_state(metric, prov_h, now=now)
        is_pinned = bool(role_override and (m.provider, m.id) == role_override)
        if is_pinned:
            reasons.insert(0, "pinned")

        # Eval Quality (0..35) — infra errors NEVER drag down intelligence score!
        eval_pct: float | None = None
        eval_infra = False
        if is_utility:
            eval_score = 0.0
        if bench is not None and not getattr(bench, "infra_error", False):
            # Guard against legacy v1 429/404 rows migrated before infra_error existed
            raw_det = (bench.details_json or "").lower()
            legacy_infra = bench.score_pct == 0.0 and any(
                tok in raw_det
                for tok in ("http 429", "rate limit", "http 404", "http 403", "http 402", "http 401")
            )
            if legacy_infra:
                eval_infra = True
                legacy_ek, _lc, _lcd = classify_error_kind(raw_det)
                err_lbl = error_kind_label(legacy_ek)
                if err_lbl:
                    reasons.append(err_lbl)
                eval_score = (cap_score / 40.0) * 22.0
            else:
                eval_pct = float(bench.score_pct)
                n = max(1, int(bench.passed_count + max(0, bench.total_tasks - bench.passed_count)))
                conf = n / (n + 2.0)
                raw_eval = (eval_pct / 100.0) * 35.0
                prior_eval = (cap_score / 40.0) * 26.0
                eval_score = conf * raw_eval + (1.0 - conf) * prior_eval
                reasons.append(f"eval {int(round(eval_pct))}%")
        else:
            if bench is not None and getattr(bench, "infra_error", False):
                eval_infra = True
                err_lbl = error_kind_label(getattr(bench, "error_kind", None) or err_kind)
                if err_lbl:
                    reasons.append(err_lbl)
            eval_score = (cap_score / 40.0) * 22.0

        # Live Health & Clean Speed (0..15)
        observed_runs = 0
        success_rate: float | None = None
        avg_latency: float | None = None
        ttft_val: float | None = None
        tps_val: float | None = None
        if metric:
            observed_runs = metric.success_count + metric.error_count
            if observed_runs > 0:
                success_rate = round(metric.success_count / observed_runs, 3)
            if metric.avg_latency_ms is not None and metric.success_count > 0:
                avg_latency = round(metric.avg_latency_ms, 1)
            if metric.ttft_ms_ewma is not None:
                ttft_val = round(metric.ttft_ms_ewma, 1)
            if metric.tps_ewma is not None:
                tps_val = round(metric.tps_ewma, 1)

        if is_utility:
            health_score = 0.0
        elif h_state == "live":
            ewma = metric.success_ewma if (metric and metric.success_ewma is not None) else 0.9
            rel_pts = max(4.0, min(10.0, 5.0 + ewma * 5.0))
            spd_ms = ttft_val if ttft_val is not None else avg_latency
            if spd_ms is None:
                spd_pts = 2.0
            elif spd_ms <= 600:
                spd_pts = 5.0
            elif spd_ms <= 1500:
                spd_pts = 4.0
            elif spd_ms <= 3000:
                spd_pts = 2.5
            else:
                spd_pts = 1.0
            spd_pts = min(5.0, spd_pts * (0.75 + 0.25 * w["speed"]))
            health_score = rel_pts + spd_pts
            reasons.append("LIVE")
        elif h_state == "unverified":
            if m.provider == "nvidia":
                if m.id in _COLD_START_VERIFIED_NVIDIA:
                    health_score = 6.5
                    reasons.append("probe: ok")
                elif m.id in _COLD_START_UNRESPONSIVE_NVIDIA:
                    health_score = 0.5
                    reasons.append("probe: slow/404")
                else:
                    health_score = 4.0
            else:
                health_score = 4.5 if free_flag else 4.0
        elif h_state == "cooldown":
            health_score = 1.0
            lbl = error_kind_label(err_kind)
            if lbl and lbl not in reasons:
                reasons.append(lbl)
        else:
            health_score = 0.0
            lbl = error_kind_label(err_kind)
            if lbl and lbl not in reasons:
                reasons.append(lbl)

        # Role Fit & Metadata (0..10)
        fit_score = 0.0
        if not is_utility:
            if m.context_length is not None:
                fit_score += min(3.0, (m.context_length / 128_000) * 1.8 * w["ctx"])
                reasons.append(f"{m.context_length // 1000}k ctx")
            if m.supports_tools is True:
                fit_score += min(3.0, 2.2 * w["tools"])
                reasons.append("tools")
            if m.supports_vision is True:
                fit_score += min(2.0, 1.3 * w["vision"])
                reasons.append("vision")
            if free_flag:
                fit_score += min(2.0, 1.6 * w["free"])
                if not m.local:
                    reasons.append("free")
            if m.local:
                fit_score += 2.0
                reasons.append("local")
            fit_score = min(10.0, fit_score)

        total_score = (
            0.0
            if is_utility
            else round(max(0.0, min(100.0, cap_score + eval_score + health_score + fit_score)), 1)
        )
        # Pure Strength Score (0..100): ignores 429/402/cooldown so "All Chat" ranks strongest AI first!
        if is_utility:
            strength_val = 0.0
        else:
            cap_70 = (cap_score / 40.0) * 70.0
            if eval_pct is not None and not eval_infra:
                eval_20 = (eval_pct / 100.0) * 20.0
            else:
                eval_20 = (cap_score / 40.0) * 14.0
            strength_val = round(max(0.0, min(100.0, cap_70 + eval_20 + fit_score)), 1)

        scored.append(
            RankedModel(
                provider=m.provider,
                id=m.id,
                display_name=m.display_name,
                local=m.local,
                is_free=True if free_flag else m.is_free,
                context_length=m.context_length,
                supports_tools=m.supports_tools,
                supports_vision=m.supports_vision,
                input_price_per_m=m.input_price_per_m,
                output_price_per_m=m.output_price_per_m,
                capabilities_known=m.capabilities_known,
                rank=0,
                heuristic_score=total_score,
                reasons=reasons or ["discovered"],
                observed_runs=observed_runs,
                success_rate=success_rate,
                avg_latency_ms=avg_latency,
                health_state="unverified" if is_utility else h_state,
                cooldown_until=cd_iso,
                last_error_kind=err_kind,
                tier=tier,
                ttft_ms=ttft_val,
                tps=tps_val,
                eval_score_pct=eval_pct,
                eval_infra_error=eval_infra,
                is_utility=is_utility,
                strength_rank=0,
                strength_score=strength_val,
                score_breakdown={
                    "capability": round(cap_score, 1),
                    "eval": round(eval_score, 1),
                    "health": round(health_score, 1),
                    "fit": round(fit_score, 1),
                },
            )
        )

    # Dual Ranking 1: pure global strength rank (ignores 429/402/dead)
    strength_ordered = sorted(
        scored,
        key=lambda r: (
            1 if r.is_utility else 0,
            -r.strength_score,
            -_model_param_billions(r.id),
            r.provider,
            r.id,
        ),
    )
    for s_idx, s_item in enumerate(strength_ordered, start=1):
        s_item.strength_rank = s_idx

    # Dual Ranking 2: LIVE routing & usability rank (Pinned > LIVE > Unverified > Cooldown > Dead)
    def _sort_key(r: RankedModel) -> tuple[int, int, float, int, str, str]:
        pinned = 1 if (role_override and (r.provider, r.id) == role_override) else 0
        if pinned:
            band = 0
        elif r.is_utility or r.health_state == "dead":
            band = 4
        elif r.health_state == "live":
            band = 1
        elif r.health_state == "unverified":
            band = 2
        else:
            band = 3
        return (band, -pinned, -r.heuristic_score, -_model_param_billions(r.id), r.provider, r.id)

    scored.sort(key=_sort_key)
    for idx, item in enumerate(scored, start=1):
        item.rank = idx
    return scored


def select_cascade_candidates(
    ranked: list[RankedModel],
    *,
    max_total: int = 12,
    skip_dead: bool = True,
) -> list[RankedModel]:
    """
    Build a smart top-down failover list across providers/tiers:
    - Always keeps #1 strongest available model first (LIVE > UNVERIFIED > COOLDOWN)
    - Round-robins subsequent slots across distinct (provider, tier) buckets so an account-wide
      429 on OpenAI or APInex immediately jumps to Groq / Sarvam / Gemini / NVIDIA / APInex free!
    """
    eligible = [
        r
        for r in ranked
        if not r.is_utility and (not skip_dead or r.health_state != "dead")
    ]
    if not eligible:
        eligible = [r for r in ranked if not r.is_utility] or list(ranked)

    # First slot stays strictly #1; remaining slots interleave distinct (provider, tier) buckets
    out: list[RankedModel] = []
    buckets: dict[tuple[str, str], list[RankedModel]] = {}
    order_keys: list[tuple[str, str]] = []
    for r in eligible:
        key = (r.provider, r.tier)
        if key not in buckets:
            buckets[key] = []
            order_keys.append(key)
        buckets[key].append(r)

    if eligible:
        first = eligible[0]
        out.append(first)
        buckets[(first.provider, first.tier)].pop(0)

    while len(out) < max_total:
        added = False
        for key in order_keys:
            b = buckets[key]
            if b:
                out.append(b.pop(0))
                added = True
                if len(out) >= max_total:
                    break
        if not added:
            break
    return out


def provider_health_summary(
    db: Session,
    ranked: list[RankedModel],
) -> list[dict[str, object]]:
    """Summarize live/unverified/cooldown/dead counts and circuit state per provider."""
    now = _utcnow()
    ph_map = _load_provider_health(db)
    grouped: dict[str, dict[str, object]] = {}
    for r in ranked:
        if r.is_utility:
            continue
        entry = grouped.setdefault(
            r.provider,
            {
                "provider": r.provider,
                "total": 0,
                "live": 0,
                "unverified": 0,
                "cooldown": 0,
                "dead": 0,
                "circuit_open": False,
                "circuit_error": None,
            },
        )
        entry["total"] = int(entry["total"]) + 1  # type: ignore[arg-type]
        entry[r.health_state] = int(entry[r.health_state]) + 1  # type: ignore[arg-type]

    for (pid, _tier), ph in ph_map.items():
        if pid in grouped and ph.cooldown_until is not None:
            cd = _as_utc(ph.cooldown_until)
            if cd and cd > now:
                grouped[pid]["circuit_open"] = True
                grouped[pid]["circuit_error"] = ph.last_error_kind

    return sorted(
        grouped.values(),
        key=lambda e: (-int(e["live"]), -int(e["total"]), str(e["provider"])),  # type: ignore[arg-type]
    )
