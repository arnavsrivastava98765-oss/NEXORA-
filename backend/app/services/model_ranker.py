from __future__ import annotations

import re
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

_ROLE_WEIGHTS: dict[RoutingRole, dict[str, float]] = {
    "CHAT": {"ctx": 0.45, "tools": 0.35, "vision": 0.25, "reliability": 1.0, "free": 0.45, "local": 0.4},
    "ARCHITECT": {"ctx": 0.9, "tools": 0.7, "vision": 0.2, "reliability": 1.1, "free": 0.3, "local": 0.2},
    "DEVELOPER": {"ctx": 0.7, "tools": 1.1, "vision": 0.1, "reliability": 1.2, "free": 0.3, "local": 0.2},
    "DEBUGGER": {"ctx": 0.8, "tools": 0.9, "vision": 0.1, "reliability": 1.2, "free": 0.3, "local": 0.2},
    "RESEARCHER": {"ctx": 1.0, "tools": 0.7, "vision": 0.2, "reliability": 1.0, "free": 0.35, "local": 0.15},
    "SECURITY": {"ctx": 0.75, "tools": 0.8, "vision": 0.1, "reliability": 1.3, "free": 0.25, "local": 0.3},
    "TESTER": {"ctx": 0.65, "tools": 0.9, "vision": 0.1, "reliability": 1.1, "free": 0.35, "local": 0.3},
    "DESIGNER": {"ctx": 0.55, "tools": 0.4, "vision": 1.4, "reliability": 0.9, "free": 0.35, "local": 0.2},
    "DOCUMENTATION": {"ctx": 0.85, "tools": 0.3, "vision": 0.2, "reliability": 0.9, "free": 0.45, "local": 0.3},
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

_GPT_VER_RE = re.compile(r"\bgpt-(\d+)(?:\.(\d+))?\b")
_GEMINI_VER_RE = re.compile(r"\bgemini-(\d+)(?:\.(\d+))?\b")
_CLAUDE_VER_RE = re.compile(r"\bclaude-(?:(opus|sonnet|haiku)-)?(\d+)(?:[.-](\d+))?\b")
_GROK_VER_RE = re.compile(r"\bgrok-(\d+)(?:\.(\d+))?\b")
_DATED_SNAPSHOT_RE = re.compile(r"-\d{4}-\d{2}-\d{2}\b|-\d{4}\b")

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


def _compute_capability_prior(model_id: str, role: RoutingRole) -> tuple[float, str, bool]:
    """
    Estimate intrinsic model intelligence tier from its canonical family & generation ID.
    Returns (score_delta, reason_label, is_non_chat_utility).
    Real benchmark evals and observed failures always override or combine on top.
    """
    low = model_id.lower()
    if any(tok in low for tok in _NON_CHAT_UTILITY_TOKENS) or low.endswith("-ada"):
        return -30.0, "non-chat utility model", True

    pts = 0.0
    label = ""

    # 1. OpenAI GPT generation parser (scales cleanly across GPT-4 / 5 / 6+)
    gm = _GPT_VER_RE.search(low)
    if gm:
        maj = int(gm.group(1))
        mn = int(gm.group(2) or 0)
        pts = min(9.5, (maj - 3.0) * 2.4 + mn * 0.25)
        if "-pro" in low or "-astra" in low:
            pts += 0.9
            label = f"GPT-{maj}.{mn} flagship tier" if mn else f"GPT-{maj} flagship tier"
        elif "codex" in low:
            pts += 1.1 if role in {"DEVELOPER", "DEBUGGER", "ARCHITECT", "SECURITY", "TESTER"} else 0.5
            label = f"GPT-{maj}.{mn} coding tier" if mn else f"GPT-{maj} coding tier"
        elif "-sol" in low or "-terra" in low:
            pts += 0.45
            label = f"GPT-{maj}.{mn} high tier" if mn else f"GPT-{maj} high tier"
        elif "-luna" in low:
            pts += 0.15
            label = f"GPT-{maj}.{mn} balanced tier" if mn else f"GPT-{maj} balanced tier"
        elif "-mini" in low:
            pts -= 0.7
            label = f"GPT-{maj}.{mn} mini tier" if mn else f"GPT-{maj} mini tier"
        elif "-nano" in low:
            pts -= 1.4
            label = f"GPT-{maj}.{mn} nano tier" if mn else f"GPT-{maj} nano tier"
        else:
            label = f"GPT-{maj}.{mn} core tier" if mn else f"GPT-{maj} core tier"
        if "-healthcare" in low:
            pts -= 2.5
            label += " (domain variant)"

    # 2. OpenAI o-series reasoning models
    elif re.search(r"\bo([1-9])(?:-|$)", low):
        om = re.search(r"\bo([1-9])(?:-|$)", low)
        ogen = int(om.group(1)) if om else 1
        pts = 3.2 + ogen * 0.8 + (0.7 if "-pro" in low else -0.4 if "-mini" in low else 0.0)
        label = f"o{ogen} reasoning tier"

    # 3. Google Gemini generation parser (scales cleanly across Gemini 2.5 / 3.x / 4.x+)
    elif _GEMINI_VER_RE.search(low):
        em = _GEMINI_VER_RE.search(low)
        maj = int(em.group(1)) if em else 2
        mn = int(em.group(2) or 0)
        pts = min(9.0, (maj - 1.5) * 2.4 + mn * 0.25)
        if any(t in low for t in ("-pro", "neon", "carbon", "argon")):
            pts += 0.9
            label = f"Gemini-{maj}.{mn} flagship tier" if mn else f"Gemini-{maj} flagship tier"
        elif any(t in low for t in ("helium", "hydrogen")):
            pts += 0.55
            label = f"Gemini-{maj} high tier"
        elif "-flash-lite" in low or low.endswith("-lite"):
            pts -= 0.9
            label = f"Gemini-{maj}.{mn} lite tier" if mn else f"Gemini-{maj} lite tier"
        elif "-flash" in low:
            pts += 0.35 if role == "CHAT" else 0.2
            label = f"Gemini-{maj}.{mn} flash tier" if mn else f"Gemini-{maj} flash tier"
        elif "omni" in low:
            pts += 0.2
            label = "Gemini omni tier"
        else:
            label = f"Gemini-{maj}.{mn} tier" if mn else f"Gemini-{maj} tier"
    elif "gemini-pro-latest" in low:
        pts, label = 5.6, "Gemini Pro alias"
    elif "gemini-flash-latest" in low:
        pts, label = 4.6, "Gemini Flash alias"
    elif "gemini-flash-lite-latest" in low:
        pts, label = 3.0, "Gemini Flash-Lite alias"
    elif "gemini-helium" in low:
        pts, label = 6.3, "Gemini Helium tier"

    # 4. Anthropic Claude generation parser
    elif _CLAUDE_VER_RE.search(low):
        cm = _CLAUDE_VER_RE.search(low)
        tier = (cm.group(1) or "") if cm else ""
        maj = int(cm.group(2)) if cm else 3
        mn = int(cm.group(3) or 0)
        pts = 3.0 + (maj - 2) * 2.0 + mn * 0.15
        if "opus" in low or tier == "opus":
            pts += 1.2
        elif "sonnet" in low or tier == "sonnet":
            pts += 0.6
        elif "haiku" in low or tier == "haiku":
            pts -= 0.5
        label = f"Claude-{maj} {tier or 'core'} tier"

    # 5. xAI Grok generation parser
    elif _GROK_VER_RE.search(low):
        km = _GROK_VER_RE.search(low)
        maj = int(km.group(1)) if km else 2
        mn = int(km.group(2) or 0)
        pts = min(8.8, 2.2 + (maj - 1) * 1.9 + mn * 0.2)
        if "-mini" in low or "-fast" in low:
            pts -= 0.4
        label = f"Grok-{maj}.{mn} tier" if mn else f"Grok-{maj} tier"

    # 6. Top open-weights & NVIDIA NIM families
    elif "nemotron-3-ultra-550b" in low:
        pts, label = 6.0, "550B Ultra flagship"
    elif "kimi-k3.1-pro" in low:
        pts, label = 5.8, "Kimi Pro flagship"
    elif "deepseek-r1" in low:
        pts, label = 5.6, "DeepSeek-R1 reasoning"
    elif "nemotron-3.5-super" in low:
        pts, label = 5.2, "120B Super flagship"
    elif "deepseek-v3" in low:
        pts, label = 5.2, "DeepSeek-V3 flagship"
    elif "sarvam-105b-conversations" in low:
        pts, label = 4.8, "Sarvam 105B dialogue"
    elif "sarvam-105b" in low:
        pts, label = 5.4, "Sarvam 105B flagship"
    elif "gpt-oss-120b" in low:
        pts, label = 5.4, "GPT-OSS 120B reasoning"
    elif "qwen3.8-27b" in low:
        pts, label = 4.2, "Qwen3.8 27B tier"
    elif "qwen3-235b" in low or "qwen4-35b" in low:
        pts, label = 4.0, "Qwen strong tier"
    elif "qwen3-32b" in low:
        pts, label = 3.9, "Qwen3 32B reasoning"
    elif "gpt-oss-20b" in low:
        pts, label = 3.4, "GPT-OSS 20B fast"
    elif "gemma-4-31b" in low:
        pts, label = 3.8, "Gemma-4 31B tier"
    elif "gemma-4-26b" in low:
        pts, label = 3.5, "Gemma-4 26B tier"
    elif "nemotron-3.5-lightning" in low:
        pts, label = 3.5, "30B Lightning tier"
    elif "llama-3.3-70b" in low or "llama-4-maverick" in low:
        pts, label = 4.6, "Llama flagship tier"
    elif "llama-4-scout" in low or "llama-3.1-70b" in low:
        pts, label = 3.8, "Llama 70B tier"
    elif "step-5" in low or "glm-5.3" in low:
        pts, label = 3.2, "frontier preview tier"
    elif "nemotron-3-nano-omni" in low:
        pts, label = 3.1, "30B reasoning omni"
    elif "minimax-m3.1" in low:
        pts, label = 2.8, "MiniMax flash tier"
    elif "inkling-2-small" in low:
        pts, label = 2.6, "Inkling small tier"
    elif "inkling-2-mini" in low:
        pts, label = 2.2, "Inkling mini tier"
    elif "poolside/laguna" in low:
        pts, label = 2.0, "Laguna fast coding"
    elif "gemma-3-12b" in low:
        pts, label = 1.6, "Gemma 12B tier"
    elif "nemotron-3.5-bolt" in low:
        pts, label = 1.4, "compact bolt tier"
    elif "cosmos-reason" in low:
        pts, label = 1.2, "compact 8B reasoner"
    elif "gemma-3-4b" in low:
        pts, label = 1.0, "compact 4B tier"
    elif "chat-latest" in low:
        pts, label = 3.2, "latest chat alias"
    elif "antigravity-preview" in low:
        pts, label = 3.4, "agentic preview tier"

    # Keep clean canonical aliases neatly above dated snapshots and previews
    if pts > 0 and (_DATED_SNAPSHOT_RE.search(low) or "-preview" in low or "-exp" in low or "-customtools" in low):
        pts -= 0.35
        if label:
            label += " · snapshot/preview"

    return pts, label, False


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
    Capability-first model ranking across all connected providers:
    1. Pinned user override (+100.0) always leads
    2. Non-chat utility models (-30.0) sit cleanly at the bottom
    3. Canonical generation & family tier (GPT-6.3 > 6.2 > 5.5 > 4.1, Gemini-4 > 3.8 > 3.1 > 2.5, etc.)
    4. Measured ModelBenchmark eval scores (-2.0..+2.0) and observed reliability (-4.0..+1.5)
    5. Hard failure penalties (HTTP 404 -30.0, timeout -20.0) and modest metadata/speed tie-breakers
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

        score = 1.0
        reasons: list[str] = []

        if role_override and (m.provider, m.id) == role_override:
            score += 100.0
            reasons.append("pinned by user")

        cap_pts, cap_label, is_utility = _compute_capability_prior(m.id, role)
        score += cap_pts
        if cap_label:
            reasons.append(cap_label)

        # Modest provider-reported metadata bonuses (never eclipse frontier capability tier)
        if not is_utility:
            if m.context_length is not None:
                ctx_pts = min(m.context_length / 128_000, 1.5) * w["ctx"]
                score += ctx_pts
                reasons.append(f"{m.context_length // 1000}k ctx")
            if m.supports_tools is True:
                score += 0.6 * w["tools"]
                reasons.append("tools")
            if m.supports_vision is True:
                score += 0.6 * w["vision"]
                reasons.append("vision")
            if m.is_free is True:
                score += 0.8 * w["free"]
                reasons.append("free tier")
            if m.local:
                score += 0.8 * w["local"]
                reasons.append("local")

        # Real observed reliability & speed (keeps fast minis from eclipsing untested flagships,
        # while still heavily demoting broken 404/timeout/failing models!)
        metric = metrics.get((m.provider, m.id))
        observed_runs = 0
        success_rate: float | None = None
        avg_latency: float | None = None
        if metric:
            observed_runs = metric.success_count + metric.error_count
            if metric.success_count == 0 and metric.error_count > 0:
                if metric.last_error and "404" in metric.last_error:
                    score -= 30.0
                    reasons.append("HTTP 404 observed")
                elif metric.last_error and (
                    "ReadTimeout" in metric.last_error or "Timeout" in metric.last_error
                ):
                    score -= 20.0
                    reasons.append("timed out")
                else:
                    score -= 8.0
                    reasons.append("failing live")
            elif observed_runs > 0:
                success_rate = round(metric.success_count / observed_runs, 3)
                if success_rate >= 0.8:
                    score += 1.5 * w["reliability"]
                elif success_rate >= 0.5:
                    score += 0.4 * w["reliability"]
                else:
                    score -= 4.0 * w["reliability"]
                reasons.append(f"{int(success_rate * 100)}% ok ({observed_runs} runs)")
            if metric.avg_latency_ms is not None:
                avg_latency = round(metric.avg_latency_ms, 1)
                if role == "CHAT" and metric.avg_latency_ms < 2500 and not is_utility:
                    score += 0.35
                    reasons.append(f"fast ({int(metric.avg_latency_ms)}ms)")
        elif m.provider == "nvidia" and not is_utility:
            if m.id in _COLD_START_VERIFIED_NVIDIA:
                score += 1.0
                reasons.append("probe: live ok")
            elif m.id in _COLD_START_UNRESPONSIVE_NVIDIA:
                score -= 10.0
                reasons.append("probe: timeout/404")

        bench = benchmarks.get((m.provider, m.id))
        if bench is not None:
            score += ((bench.score_pct / 100.0) - 0.5) * 4.0
            reasons.append(f"eval {int(bench.score_pct)}% ({bench.passed_count}/{bench.total_tasks})")

        if not reasons:
            reasons.append("discovered")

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
