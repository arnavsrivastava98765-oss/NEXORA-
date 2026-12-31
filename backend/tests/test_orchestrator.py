from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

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
from app.models.entities import RoleBrainPack
from app.services.model_ranker import rank_models_for_role
from app.services.orchestrator import (
    assign_models_to_subtasks,
    build_friday_system_context,
    decompose_task_with_leader,
    format_team_brief_for_supervisor,
    run_team_drafts,
    select_leader_candidates,
    select_team_plan,
)


class _StubMultiModelAdapter(ProviderAdapter):
    id = "nvidia"  # type: ignore[assignment]
    label = "NVIDIA NIM"
    local = False

    def __init__(self, settings: Settings, *, fail_model: str | None = None) -> None:
        super().__init__(settings)
        self.fail_model = fail_model
        self.called: list[str] = []

    def status(self) -> ProviderStatus:
        return ProviderStatus(
            id="nvidia",
            label="NVIDIA NIM",
            configured=True,
            local=False,
            hosted_disclosure_required=True,
            secret_source="env",
            endpoint_host="https://integrate.api.nvidia.com/v1",
            verification_status="reachable",
        )

    async def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(provider="nvidia", id="nvidia/nemotron-3.5-lightning-30b-a3b", display_name="Lightning", local=False, is_free=True),
            ModelInfo(provider="nvidia", id="qwen/qwen4-35b-a3b", display_name="Qwen4", local=False, is_free=True),
            ModelInfo(provider="nvidia", id="nvidia/nemotron-3.5-super-vl-120b-a12b", display_name="SuperVL", local=False, is_free=True),
        ]

    async def stream_chat(self, payload: ChatPayload) -> AsyncIterator[StreamChunk]:
        self.called.append(payload.model)
        if self.fail_model and payload.model == self.fail_model:
            raise ProviderError("HTTP 429 rate limited", provider="nvidia", status_code=429, retryable=True)
        yield StreamChunk(delta=f"Draft from {payload.model}")
        yield StreamChunk(done=True)


def test_system_context_includes_live_facts_and_zero_secrets(tmp_settings: Settings) -> None:
    secret_val = "nvapi-" + "Z" * 40
    cfg = tmp_settings.model_copy(update={"nvidia_api_key": secret_val})
    eng, sf = init_db(cfg)
    Base.metadata.create_all(bind=eng)
    ad = _StubMultiModelAdapter(cfg)
    models = asyncio.run(ad.list_models())
    with sf() as db:
        db.add(RoleBrainPack(role="DEVELOPER", custom_instructions="Use strict types.", lessons_json='["Keep diffs tiny."]'))
        db.commit()
        ranked = rank_models_for_role(models, "CHAT", db)
        ctx = build_friday_system_context(
            cfg,
            db,
            {"nvidia": ad},
            models,
            ranked,
            None,
            routing_mode="all",
            role_overrides={},
        )
    assert secret_val not in ctx
    assert "nvidia/nemotron-3.5-lightning-30b-a3b" in ctx
    assert "qwen/qwen4-35b-a3b" in ctx
    assert "Auto-Ranker" in ctx
    assert "DEVELOPER" in ctx
    assert "lessons=1" in ctx
    assert "Media:" in ctx
    assert "Workspace:" in ctx


def test_select_team_plan_fast_vs_diverse_multi_agent(tmp_settings: Settings) -> None:
    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    ad = _StubMultiModelAdapter(tmp_settings)
    models = asyncio.run(ad.list_models())
    with sf() as db:
        assert select_team_plan("hi", "CHAT", models, db, mode="all", role_overrides={}) == []
        plan = select_team_plan(
            "Build a FastAPI login endpoint with unit tests and a full security audit",
            "DEVELOPER",
            models,
            db,
            mode="all",
            role_overrides={},
        )
    assert 2 <= len(plan) <= 3
    first_models = {(cands[0].provider, cands[0].id) for _role, cands in plan}
    assert len(first_models) == len(plan), "Specialists should receive distinct healthy lead models"


def test_run_team_drafts_parallel_and_failover(tmp_settings: Settings) -> None:
    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    ad = _StubMultiModelAdapter(tmp_settings, fail_model="qwen/qwen4-35b-a3b")
    models = asyncio.run(ad.list_models())
    with sf() as db:
        plan = select_team_plan(
            "Delegate to your team: design and implement an API with security checks",
            "DEVELOPER",
            models,
            db,
            mode="all",
            role_overrides={},
        )
    drafts = asyncio.run(
        run_team_drafts(
            plan,
            "Design and implement an API with security checks",
            [{"role": "user", "content": "Design and implement an API with security checks"}],
            {"nvidia": ad},
            sf,
            tmp_settings,
            "signature",
        )
    )
    assert len(drafts) >= 2
    assert all(d["status"] == "complete" for d in drafts)
    brief = format_team_brief_for_supervisor(drafts)
    assert "REAL SPECIALIST TEAM OUTPUTS" in brief
    assert "Draft from" in brief


def test_leader_picks_strongest_healthy_model_and_reserves_it_from_workers(tmp_settings: Settings) -> None:
    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    models = [
        ModelInfo(provider="nvidia", id="poolside/laguna-xs-2.1", display_name="Laguna", local=False, is_free=True),
        ModelInfo(provider="nvidia", id="nvidia/nemotron-3.5-lightning-30b-a3b", display_name="Lightning", local=False, is_free=True),
        ModelInfo(provider="nvidia", id="nvidia/nemotron-3.5-super-vl-120b-a12b", display_name="SuperVL", local=False, is_free=True),
        ModelInfo(provider="nvidia", id="nvidia/nemotron-3-ultra-550b-a55b", display_name="Ultra550B", local=False, is_free=True),
        ModelInfo(provider="nvidia", id="moonshotai/kimi-k3.1-pro", display_name="TimedOutPro", local=False, is_free=True),
    ]
    with sf() as db:
        leaders = select_leader_candidates(models, db, mode="all", role_overrides={})
        assert leaders[0].id == "nvidia/nemotron-3-ultra-550b-a55b"
        assert leaders[-1].id == "moonshotai/kimi-k3.1-pro"

        assigned = assign_models_to_subtasks(
            [("DEVELOPER", "Write auth endpoints."), ("TESTER", "Write pytest cases.")],
            models,
            db,
            mode="all",
            role_overrides={},
            leader_top=(leaders[0].provider, leaders[0].id),
        )
    assert len(assigned) == 2
    worker_leads = {cands[0].id for _r, _sub, cands in assigned}
    assert "nvidia/nemotron-3-ultra-550b-a55b" not in worker_leads
    assert len(worker_leads) == 2


class _PlannerStubAdapter(ProviderAdapter):
    id = "nvidia"  # type: ignore[assignment]
    label = "NVIDIA NIM"
    local = False

    def __init__(self, settings: Settings, reply: str) -> None:
        super().__init__(settings)
        self.reply = reply
        self.seen_prompts: list[str] = []

    def status(self) -> ProviderStatus:
        return ProviderStatus(
            id="nvidia",
            label="NVIDIA NIM",
            configured=True,
            local=False,
            hosted_disclosure_required=True,
            secret_source="env",
            endpoint_host="https://integrate.api.nvidia.com/v1",
            verification_status="reachable",
        )

    async def list_models(self) -> list[ModelInfo]:
        return []

    async def stream_chat(self, payload: ChatPayload) -> AsyncIterator[StreamChunk]:
        self.seen_prompts.append(payload.messages[-1]["content"])
        yield StreamChunk(delta=self.reply)
        yield StreamChunk(done=True)


def test_decompose_task_with_leader_custom_subtasks_and_fallback(tmp_settings: Settings) -> None:
    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    models = [
        ModelInfo(provider="nvidia", id="nvidia/nemotron-3-ultra-550b-a55b", display_name="Ultra", local=False, is_free=True),
        ModelInfo(provider="nvidia", id="qwen/qwen4-35b-a3b", display_name="Qwen4", local=False, is_free=True),
    ]
    with sf() as db:
        leaders = select_leader_candidates(models, db, mode="all", role_overrides={})

    good_reply = (
        '{"assignments":['
        '{"role":"DEVELOPER","subtask":"Build JWT login handler in FastAPI with bcrypt."},'
        '{"role":"SECURITY","subtask":"Audit token expiry, brute-force limits, and timing attacks."}'
        "]}"
    )
    ad_good = _PlannerStubAdapter(tmp_settings, good_reply)
    assignments = asyncio.run(
        decompose_task_with_leader("Build login", ["DEVELOPER", "SECURITY"], leaders, {"nvidia": ad_good}, sf, tmp_settings)
    )
    assert assignments == [
        ("DEVELOPER", "Build JWT login handler in FastAPI with bcrypt."),
        ("SECURITY", "Audit token expiry, brute-force limits, and timing attacks."),
    ]

    # Invalid JSON falls back cleanly to distinct deterministic subtasks
    ad_bad = _PlannerStubAdapter(tmp_settings, "not json at all")
    fb = asyncio.run(
        decompose_task_with_leader("Build login", ["DEVELOPER", "TESTER"], leaders, {"nvidia": ad_bad}, sf, tmp_settings)
    )
    assert [r for r, _s in fb] == ["DEVELOPER", "TESTER"]
    assert fb[0][1] != fb[1][1]
