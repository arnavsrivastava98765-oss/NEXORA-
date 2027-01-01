from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import Settings
from app.database.session import Base, init_db
from app.integrations.providers import (
    ChatPayload,
    ModelInfo,
    ProviderAdapter,
    ProviderError,
    ProviderStatus,
    StreamChunk,
)
from app.models.entities import ModelMetric
from app.services.benchmark import (
    benchmark_single_model,
    build_benchmark_tasks,
    grade_task,
    probe_all_providers,
)
from app.services.model_ranker import (
    _compute_capability_prior,
    model_tier_for_id,
    rank_models_for_role,
    record_model_outcome,
    select_cascade_candidates,
)


class _StubAdapter(ProviderAdapter):
    def __init__(self, pid: str, fail_msg: str | None = None, reply: str = "OK") -> None:
        self.id = pid  # type: ignore[assignment]
        self.label = pid
        self.local = False
        self.fail_msg = fail_msg
        self.reply = reply
        self.calls = 0

    def status(self) -> ProviderStatus:
        return ProviderStatus(
            id=self.id,
            label=self.label,
            configured=True,
            local=False,
            hosted_disclosure_required=True,
            secret_source="env",
            endpoint_host="https://example.test",
            verification_status="untested",
        )

    async def list_models(self) -> list[ModelInfo]:
        return []

    async def stream_chat(self, payload: ChatPayload):  # type: ignore[override]
        self.calls += 1
        if self.fail_msg:
            raise ProviderError(self.fail_msg, provider=self.id)
        yield StreamChunk(delta=self.reply)
        yield StreamChunk(done=True)


def test_capability_priors_normalized_and_hyphenless_sarvam_ids() -> None:
    c_opus, _, _ = _compute_capability_prior("claude-opus-5.6", "CHAT")
    c_gpt, _, _ = _compute_capability_prior("gpt-6.3-astra", "CHAT")
    c_ds_pro, _, _ = _compute_capability_prior("deepseekv4-pro", "CHAT")
    c_ds_flash, _, _ = _compute_capability_prior("deepseekv4.1-flash-1017", "CHAT")
    c_glm, _, _ = _compute_capability_prior("glm5.3", "CHAT")
    c_qwen, _, _ = _compute_capability_prior("qwen38-27b", "CHAT")
    c_gemma, _, _ = _compute_capability_prior("gemma4", "CHAT")

    assert 0.0 <= c_opus <= 40.0
    assert 0.0 <= c_gpt <= 40.0
    assert abs(c_opus - c_gpt) <= 4.0
    assert c_ds_pro > c_ds_flash
    assert c_glm > 24.0
    assert c_qwen > 25.0
    assert c_gemma > 22.0


def test_tier_isolation_and_cooldown_recovery(tmp_settings: Settings) -> None:
    assert model_tier_for_id("apinex", "free/claude-opus-4.6") == "free"
    assert model_tier_for_id("apinex", "claude-opus-5.6") == "paid"

    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    models = [
        ModelInfo(provider="apinex", id="claude-opus-5.6", display_name="Claude Opus 5.6", local=False),
        ModelInfo(provider="apinex", id="free/claude-opus-4.6", display_name="Claude Opus 4.6 Free", local=False),
        ModelInfo(provider="groq", id="openai/gpt-oss-120b", display_name="GPT-OSS 120B", local=False),
    ]
    with sf() as db:
        # 2x 429 on paid APInex trips paid breaker ONLY — free/* and Groq stay unblocked!
        record_model_outcome(db, "apinex", "claude-opus-5.6", success=False, error_message="HTTP 429 rate limit")
        record_model_outcome(db, "apinex", "claude-sonnet-5.6", success=False, error_message="HTTP 429 rate limit")
        record_model_outcome(db, "groq", "openai/gpt-oss-120b", success=True, latency_ms=420, ttft_ms=180)
        ranked = rank_models_for_role(models, "CHAT", db)
        by_id = {r.id: r for r in ranked}
        assert ranked[0].id == "openai/gpt-oss-120b"
        assert by_id["openai/gpt-oss-120b"].health_state == "live"
        assert by_id["free/claude-opus-4.6"].health_state == "unverified"
        assert by_id["claude-opus-5.6"].health_state == "cooldown"
        # Failed 429 must never pollute clean latency
        assert by_id["claude-opus-5.6"].avg_latency_ms is None

        # Simulate expired cooldown -> auto-recovers back to unverified
        row = db.query(ModelMetric).filter_by(provider="apinex", model="claude-opus-5.6").first()
        assert row is not None
        row.cooldown_until = datetime.now(UTC) - timedelta(seconds=5)
        db.commit()
        cascade = select_cascade_candidates(ranked, max_total=3)
        assert cascade[0].id == "openai/gpt-oss-120b"
        assert {c.provider for c in cascade} == {"groq", "apinex"}


@pytest.mark.asyncio
async def test_benchmark_aborts_on_first_429_and_probe_stops_on_403(tmp_settings: Settings) -> None:
    ad_429 = _StubAdapter("apinex", fail_msg="apinex rate limit reached (HTTP 429).")
    res = await benchmark_single_model(ad_429, "claude-opus-5.6")
    assert ad_429.calls == 1
    assert res["infra_error"] is True
    assert res["error_kind"] == "quota_429"
    assert res["avg_latency_ms"] is None

    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    ad_ok = _StubAdapter("groq", reply="OK")
    ad_403 = _StubAdapter("custom_openai", fail_msg="HTTP 403 denied access")
    with sf() as db:
        models = [
            ModelInfo(provider="groq", id="openai/gpt-oss-120b", display_name="GPT-OSS 120B", local=False),
            ModelInfo(provider="custom_openai", id="grok-4", display_name="Grok 4", local=False),
            ModelInfo(provider="custom_openai", id="grok-3", display_name="Grok 3", local=False),
        ]
        ranked = rank_models_for_role(models, "CHAT", db)
    sweep = await probe_all_providers(
        ranked,
        {"groq": ad_ok, "custom_openai": ad_403},
        sf,
        per_provider=2,
        max_total=10,
    )
    assert sweep["live_count"] == 1
    assert sweep["dead_count"] == 1
    assert ad_403.calls == 1  # Stopped immediately on HTTP 403!


def test_dynamic_benchmark_tasks_grade_properly() -> None:
    tasks = build_benchmark_tasks(seed=7)
    assert len(tasks) == 6
    logic = next(t for t in tasks if t["id"] == "logic_dynamic")
    ok, _, _ = grade_task(logic, f"Working out...\n{logic['expected']}")
    assert ok is True
    bf = next(t for t in tasks if t["id"] == "bug_fix")
    ok_bf, _, _ = grade_task(
        bf,
        "def first_even(nums):\n    i = 0\n    while i < len(nums):\n        if nums[i] % 2 == 0:\n            return nums[i]\n        i += 1\n    return None",
    )
    assert ok_bf is True


@pytest.mark.asyncio
async def test_wave_scanner_short_circuits_and_completes_catalog(tmp_settings: Settings) -> None:
    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    # Wave 1: apinex:paid trips on billing_402 and skips the remaining 9 instantly!
    models_b = [
        *[ModelInfo(provider="apinex", id=f"claude-paid-{i}", display_name=f"Claude-{i}", local=False) for i in range(10)],
        *[ModelInfo(provider="groq", id=f"groq-m-{i}", display_name=f"Groq-{i}", local=False) for i in range(3)],
    ]
    with sf() as db:
        ranked_b = rank_models_for_role(models_b, "CHAT", db)

    ad_paid = _StubAdapter("apinex", fail_msg="apinex returned HTTP 402: balance required.")
    ad_groq = _StubAdapter("groq", reply="OK")
    ads = {"apinex": ad_paid, "groq": ad_groq}

    w1 = await probe_all_providers(ranked_b, ads, sf, per_provider=2, max_total=10, include_live=True)
    assert ad_paid.calls == 1
    assert w1["live_count"] == 2
    assert "apinex:paid" in w1["blocked_buckets"]
    assert len(w1["skipped_keys"]) == 9
    assert w1["remaining_count"] == 1

    # Wave 2: picks up the last Groq model and finishes 100% of catalog
    w2 = await probe_all_providers(
        ranked_b,
        ads,
        sf,
        per_provider=2,
        max_total=10,
        exclude_keys=set(w1["scanned_keys"]) | set(w1["skipped_keys"]),
        blocked_buckets=set(w1["blocked_buckets"]),
        include_live=True,
    )
    assert w2["probed_count"] == 1
    assert w2["live_count"] == 1
    assert w2["remaining_count"] == 0


def test_live_model_never_masked_by_sibling_429(tmp_settings: Settings) -> None:
    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    models = [
        ModelInfo(provider="gemini", id="gemini-4-hydrogen", display_name="Hydrogen", local=False),
        ModelInfo(provider="gemini", id="gemini-pro-latest", display_name="Pro", local=False),
    ]
    with sf() as db:
        record_model_outcome(db, "gemini", "gemini-4-hydrogen", success=True, latency_ms=1200, ttft_ms=800)
        record_model_outcome(db, "gemini", "gemini-pro-latest", success=False, error_message="HTTP 429 rate limit")
        ranked = rank_models_for_role(models, "CHAT", db)
        by_id = {r.id: r for r in ranked}
        assert by_id["gemini-4-hydrogen"].health_state == "live"
        assert by_id["gemini-pro-latest"].health_state == "cooldown"


def test_dual_strength_vs_live_rankings(tmp_settings: Settings) -> None:
    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    models = [
        ModelInfo(provider="openai", id="gpt-6.3-astra", display_name="GPT-6.3 Astra", local=False),
        ModelInfo(provider="groq", id="allam-2-7b", display_name="Allam 2 7B", local=False),
    ]
    with sf() as db:
        record_model_outcome(db, "openai", "gpt-6.3-astra", success=False, error_message="HTTP 429 rate limit")
        record_model_outcome(db, "groq", "allam-2-7b", success=True, latency_ms=220, ttft_ms=190)
        ranked = rank_models_for_role(models, "CHAT", db)
        by_id = {r.id: r for r in ranked}
        # Strength tab ranks strongest AI #1 even if rate-limited!
        assert by_id["gpt-6.3-astra"].strength_rank == 1
        assert by_id["allam-2-7b"].strength_rank == 2
        # Live/router rank strictly puts working LIVE model #1!
        assert by_id["allam-2-7b"].rank == 1
        assert by_id["gpt-6.3-astra"].rank == 2
