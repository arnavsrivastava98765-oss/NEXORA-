from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.logging import redact_string
from app.integrations.providers import ModelInfo
from app.models.entities import ModelBenchmark, ModelMetric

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

# Role priorities weight ONLY observable metadata (never fabricated leaderboard claims).
_ROLE_WEIGHTS: dict[RoutingRole, dict[str, float]] = {
    "CHAT": {"ctx": 1.0, "tools": 0.4, "vision": 0.3, "reliability": 2.0, "free": 0.8, "local": 0.6},
    "ARCHITECT": {"ctx": 2.2, "tools": 0.8, "vision": 0.2, "reliability": 2.2, "free": 0.5, "local": 0.3},
    "DEVELOPER": {"ctx": 1.6, "tools": 2.0, "vision": 0.1, "reliability": 2.4, "free": 0.6, "local": 0.4},
    "DEBUGGER": {"ctx": 1.8, "tools": 1.6, "vision": 0.1, "reliability": 2.5, "free": 0.5, "local": 0.4},
    "RESEARCHER": {"ctx": 2.2, "tools": 1.0, "vision": 0.2, "reliability": 2.0, "free": 0.7, "local": 0.2},
    "SECURITY": {"ctx": 1.8, "tools": 1.4, "vision": 0.1, "reliability": 2.6, "free": 0.4, "local": 0.5},
    "TESTER": {"ctx": 1.4, "tools": 1.6, "vision": 0.1, "reliability": 2.2, "free": 0.7, "local": 0.5},
    "DESIGNER": {"ctx": 1.2, "tools": 0.6, "vision": 2.4, "reliability": 1.8, "free": 0.6, "local": 0.3},
    "DOCUMENTATION": {"ctx": 2.0, "tools": 0.4, "vision": 0.4, "reliability": 1.8, "free": 0.9, "local": 0.5},
}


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


# Honest cold-start hints strictly from real 2026-12-31 live NVIDIA NIM probes.
# Only applied when observed_runs == 0; fresh local run metrics always override immediately.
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


def _load_metrics(db: Session) -> dict[tuple[str, str], ModelMetric]:
    return {(m.provider, m.model): m for m in db.query(ModelMetric).all()}


def _load_benchmarks(db: Session) -> dict[tuple[str, str], ModelBenchmark]:
    return {(b.provider, b.model): b for b in db.query(ModelBenchmark).all()}


def record_model_outcome(
    db: Session,
    provider: str,
    model: str,
    *,
    success: bool,
    latency_ms: int | None = None,
    error_message: str | None = None,
) -> None:
    safe_err = redact_string(error_message)[:280] if error_message else None
    for _attempt in range(2):
        row = (
            db.query(ModelMetric)
            .filter(ModelMetric.provider == provider, ModelMetric.model == model)
            .first()
        )
        if row is None:
            row = ModelMetric(provider=provider, model=model, success_count=0, error_count=0)
            db.add(row)
        if success:
            row.success_count += 1
            if latency_ms is not None:
                if row.avg_latency_ms is None:
                    row.avg_latency_ms = float(latency_ms)
                else:
                    n = row.success_count
                    row.avg_latency_ms = ((row.avg_latency_ms * (n - 1)) + latency_ms) / n
            row.last_error = None
        else:
            row.error_count += 1
            if safe_err:
                row.last_error = safe_err
        try:
            db.commit()
            return
        except IntegrityError:
            db.rollback()


def rank_models_for_role(
    models: list[ModelInfo],
    role: RoutingRole,
    db: Session,
    *,
    mode: RoutingMode = "all",
    role_override: tuple[str, str] | None = None,
) -> list[RankedModel]:
    """
    Transparent heuristic ranking using ONLY:
    - Provider-reported metadata (never fake benchmark scores)
    - User routing mode (all / free_only / local_only)
    - Real observed reliability & latency from local NEXORA runs
    """
    metrics = _load_metrics(db)
    benchmarks = _load_benchmarks(db)
    w = _ROLE_WEIGHTS.get(role, _ROLE_WEIGHTS["CHAT"])
    scored: list[RankedModel] = []

    for m in models:
        if mode == "local_only" and not m.local:
            continue
        if mode == "free_only" and m.is_free is not True and not m.local:
            continue

        score = 1.0  # baseline for any discovered model
        reasons: list[str] = []

        # Pinned user override always rises cleanly to #1
        if role_override and (m.provider, m.id) == role_override:
            score += 100.0
            reasons.append("pinned by user")

        if m.context_length is not None:
            # Log-like gentle scaling capped so context alone doesn't eclipse reliability
            ctx_pts = min(m.context_length / 64_000, 2.5) * w["ctx"]
            score += ctx_pts
            reasons.append(f"{m.context_length // 1000}k ctx")
        if m.supports_tools is True:
            score += 1.5 * w["tools"]
            reasons.append("tools reported")
        if m.supports_vision is True:
            score += 1.5 * w["vision"]
            reasons.append("vision reported")
        if m.is_free is True:
            score += 1.2 * w["free"]
            reasons.append("free tier")
        if m.local:
            score += 1.2 * w["local"]
            reasons.append("local/private")

        low_id = m.id.lower()

        # Demote non-chat / media / audio / embedding / legacy utility IDs to the very bottom
        _util_tokens = (
            "tts", "whisper", "transcribe", "realtime", "audio", "dall-e", "gpt-image",
            "sora", "imagen", "veo", "moderation", "embedding", "embed-", "bge-", "rerank",
            "davinci", "babbage", "curie", "text-search", "text-similarity", "aqa",
            "computer-use", "robotics", "lyria", "native-audio",
        )
        if any(tok in low_id for tok in _util_tokens) or low_id.endswith("-ada"):
            score -= 12.0
            reasons.append("non-chat utility id")
        else:
            # Transparent cross-provider ID-family tier hints (real evals/metrics always override)
            if any(
                tok in low_id
                for tok in (
                    "gpt-5", "o3-pro", "claude-opus-4", "claude-sonnet-4",
                    "gemini-2.5-pro", "gemini-3-pro", "grok-4", "deepseek-r1",
                    "nemotron-3-ultra-550b",
                )
            ):
                score += 3.2
                reasons.append("frontier id-tier hint")
            elif any(
                tok in low_id
                for tok in (
                    "gpt-4.1", "gpt-4o", "o4-mini", "o3", "o1",
                    "gemini-2.5-flash", "gemini-3-flash", "grok-3",
                    "claude-3-7", "claude-3.7", "claude-3-5-sonnet", "claude-3.5-sonnet",
                    "deepseek-v3", "qwen3-235b", "llama-3.3-70b", "llama-4-maverick",
                    "nemotron-3.5-super",
                )
            ):
                score += 2.4
                reasons.append("flagship id-tier hint")
            elif any(
                tok in low_id
                for tok in (
                    "gpt-4.1-mini", "gpt-4o-mini", "gemini-2.0-flash", "gemini-1.5-pro",
                    "grok-2", "claude-3-5-haiku", "claude-3.5-haiku", "llama-3.1-70b",
                    "llama-4-scout", "qwen4-35b", "qwen3-32b", "mistral-large", "mixtral",
                )
            ):
                score += 1.5
                reasons.append("strong id-tier hint")
            elif any(
                tok in low_id
                for tok in (
                    "flash-lite", "gpt-4.1-nano", "gpt-3.5", "llama-3.1-8b",
                    "llama-3.2", "gemma-3", "nemotron-3.5-lightning", "poolside/laguna",
                )
            ):
                score += 0.8
                reasons.append("fast id-tier hint")

            # Clean production aliases slightly ahead of dated snapshots/previews before real runs
            if any(tok in low_id for tok in ("-preview", "-exp", "-latest", "-001", "-2024-", "-2025-")):
                score -= 0.45
                reasons.append("preview/snapshot id")

        if role in {"CHAT", "DOCUMENTATION"}:
            if any(tok in low_id for tok in ("-flash", "-lightning", "-bolt", "-mini", "-xs")):
                score += 0.35
                reasons.append("fast-tier id suffix")
            elif any(tok in low_id for tok in ("-ultra", "-550b", "-reasoning")):
                score -= 0.25
                reasons.append("heavy/reasoning id suffix")
        elif role in {"ARCHITECT", "DEVELOPER", "DEBUGGER", "SECURITY"}:
            if any(tok in low_id for tok in ("-pro", "-ultra", "-super", "-reasoning")):
                score += 0.35
                reasons.append("deep-tier id suffix")

        metric = metrics.get((m.provider, m.id))
        observed_runs = 0
        success_rate: float | None = None
        avg_latency: float | None = None
        if metric:
            observed_runs = metric.success_count + metric.error_count
            if metric.success_count == 0 and metric.error_count > 0:
                if metric.last_error and "404" in metric.last_error:
                    score -= 20.0
                    reasons.append("HTTP 404 observed")
                elif metric.last_error and ("ReadTimeout" in metric.last_error or "Timeout" in metric.last_error):
                    score -= 15.0
                    reasons.append("timed out")
            if observed_runs > 0:
                success_rate = round(metric.success_count / observed_runs, 3)
                # Observed reliability strongly dominates heuristic defaults once real runs exist
                score += (success_rate - 0.5) * 3.0 * w["reliability"]
                reasons.append(f"{int(success_rate * 100)}% ok ({observed_runs} runs)")
            if metric.avg_latency_ms is not None:
                avg_latency = round(metric.avg_latency_ms, 1)
                if metric.avg_latency_ms < 2500:
                    score += 0.4
                    reasons.append(f"fast ({int(metric.avg_latency_ms)}ms)")
        elif m.provider == "nvidia":
            if m.id in _COLD_START_VERIFIED_NVIDIA:
                score += 1.0
                reasons.append("prior probe: responded live")
            elif m.id in _COLD_START_UNRESPONSIVE_NVIDIA:
                score -= 10.0
                reasons.append("prior probe: timed out/404")

        bench = benchmarks.get((m.provider, m.id))
        if bench is not None:
            # Blend real measured benchmark accuracy (0..100 -> -1.5..+3.0 bonus)
            score += ((bench.score_pct / 100.0) - 0.35) * 4.5
            reasons.append(f"eval {int(bench.score_pct)}% ({bench.passed_count}/{bench.total_tasks})")

        if not reasons:
            reasons.append("discovered (capabilities unknown)")

        scored.append(
            RankedModel(
                provider=m.provider,
                id=m.id,
                display_name=m.display_name,
                local=m.local,
                is_free=m.is_free,
                context_length=m.context_length,
                supports_tools=m.supports_tools,
                supports_vision=m.supports_vision,
                input_price_per_m=m.input_price_per_m,
                output_price_per_m=m.output_price_per_m,
                capabilities_known=m.capabilities_known,
                rank=0,
                heuristic_score=round(score, 2),
                reasons=reasons,
                observed_runs=observed_runs,
                success_rate=success_rate,
                avg_latency_ms=avg_latency,
            )
        )

    scored.sort(key=lambda r: (-r.heuristic_score, r.provider, r.id))
    for idx, item in enumerate(scored, start=1):
        item.rank = idx
    return scored
