from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi.testclient import TestClient

from app.agents.roles import format_brain_pack_directive, run_supervised_task, select_chat_role
from app.core.config import Settings
from app.core.logging import redact_string
from app.database.session import init_db
from app.integrations.providers import (
    ChatPayload,
    ModelInfo,
    NvidiaNimAdapter,
    ProviderAdapter,
    ProviderError,
    ProviderStatus,
    StreamChunk,
    _is_chat_candidate_id,
)
from app.models.entities import AgentTask, RoleBrainPack


def test_redact_nvidia_and_groq_keys() -> None:
    fake_nv = "nvapi-" + "A" * 40
    fake_gsk = "gsk_" + "B" * 40
    assert "[REDACTED]" in redact_string(f"error with {fake_nv}")
    assert fake_nv not in redact_string(f"error with {fake_nv}")
    assert "[REDACTED]" in redact_string(f"error with {fake_gsk}")
    assert fake_gsk not in redact_string(f"error with {fake_gsk}")


def test_nvidia_chat_filter_and_adapter_metadata(tmp_settings: Settings, monkeypatch) -> None:
    assert _is_chat_candidate_id("meta/llama-3.3-70b-instruct") is True
    assert _is_chat_candidate_id("deepseek-ai/deepseek-r1") is True
    assert _is_chat_candidate_id("minimaxai/minimax-m3.1-flash") is True
    assert _is_chat_candidate_id("nvidia/nv-embedqa-e5-v5") is False
    assert _is_chat_candidate_id("nvidia/nv-rerankqa-mistral-4b-v3") is False
    assert _is_chat_candidate_id("openai/whisper-large-v3") is False
    assert _is_chat_candidate_id("fastino/gliner2-pii") is False
    assert _is_chat_candidate_id("bigcode/starcoder2-15b") is False
    assert _is_chat_candidate_id("nvidia/ai-synthetic-video-detector") is False
    assert _is_chat_candidate_id("nvidia/ising-calibration-1.5-31b") is False
    assert _is_chat_candidate_id("nvidia/riva-translate-4b-instruct-v2") is False

    cfg = tmp_settings.model_copy(update={"nvidia_api_key": "nvapi-" + "x" * 32})
    ad = NvidiaNimAdapter(cfg)
    st = ad.status()
    assert st.configured is True
    assert st.secret_source == "env"
    assert st.hosted_disclosure_required is True

    async def fake_get_json(_url: str, headers=None):
        return {
            "data": [
                {"id": "nvidia/nemotron-3-nano", "name": "Nemotron 3 Nano"},
                {"id": "nvidia/nv-embedqa-e5-v5", "name": "Embed QA"},
            ]
        }

    monkeypatch.setattr(ad, "_get_json_with_retry", fake_get_json)
    models = asyncio.run(ad.list_models())
    assert [m.id for m in models] == ["nvidia/nemotron-3-nano"]
    assert models[0].is_free is True


def test_provider_config_validation_and_brain_packs_api(client: TestClient) -> None:
    # Reject insecure remote http:// URL
    bad_url = client.put("/api/v1/providers/config", json={"custom_openai_base_url": "http://example.com/v1"})
    assert bad_url.status_code == 400

    # Reject malformed Cloudflare Account ID
    bad_cf = client.put("/api/v1/providers/config", json={"cloudflare_account_id": "bad id!!"})
    assert bad_cf.status_code == 400

    # Accept valid HTTPS custom URL + valid alphanumeric Cloudflare Account ID
    good = client.put(
        "/api/v1/providers/config",
        json={
            "custom_openai_base_url": "https://api.example.com/v1",
            "cloudflare_account_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90",
        },
    )
    assert good.status_code == 200
    assert good.json()["custom_openai_base_url"] == "https://api.example.com/v1"

    # Verify NVIDIA appears first in /providers
    providers = client.get("/api/v1/providers").json()
    assert providers[0]["id"] == "nvidia"

    # Brain Packs CRUD + Teach lesson endpoint
    packs = client.get("/api/v1/agents/brain-packs")
    assert packs.status_code == 200
    assert len(packs.json()) == 8

    put_res = client.put(
        "/api/v1/agents/brain-packs/DEVELOPER",
        json={
            "custom_instructions": "Use strict TypeScript and Vitest.",
            "examples": [{"input": "Add util", "output": "export function add(a: number, b: number) { return a + b; }"}],
            "lessons": ["Always validate input bounds."],
        },
    )
    assert put_res.status_code == 200
    assert put_res.json()["custom_instructions"] == "Use strict TypeScript and Vitest."

    teach_res = client.post(
        "/api/v1/agents/brain-packs/developer/lessons",
        json={"lesson": "Keep diffs minimal."},
    )
    assert teach_res.status_code == 200
    assert "Keep diffs minimal." in teach_res.json()["lessons"]

    unknown = client.post("/api/v1/agents/brain-packs/INVALID/lessons", json={"lesson": "nope"})
    assert unknown.status_code == 404


def test_format_brain_pack_directive_merges_fields() -> None:
    pack = RoleBrainPack(
        role="SECURITY",
        custom_instructions="Check SSRF first.",
        examples_json=json.dumps([{"input": "fetch(url)", "output": "Reject private IPs"}]),
        lessons_json=json.dumps(["Always check redirects."]),
    )
    out = format_brain_pack_directive("Base directive.", pack)
    assert "Base directive." in out
    assert "Check SSRF first." in out
    assert "Always check redirects." in out
    assert "Reject private IPs" in out
    assert "never override accuracy, safety, or honesty" in out


class _FailFirstThenSucceedAdapter(ProviderAdapter):
    id = "nvidia"  # type: ignore[assignment]
    label = "NVIDIA NIM"
    local = False

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.calls: list[str] = []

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
            ModelInfo(provider="nvidia", id="a-first-model", display_name="First", local=False, is_free=True),
            ModelInfo(provider="nvidia", id="b-second-model", display_name="Second", local=False, is_free=True),
        ]

    async def stream_chat(self, payload: ChatPayload) -> AsyncIterator[StreamChunk]:
        self.calls.append(payload.model)
        if payload.model == "a-first-model":
            raise ProviderError("HTTP 429 rate limited", provider="nvidia", status_code=429, retryable=True)
        yield StreamChunk(delta='{"summary": "Recovered on backup model."}')
        yield StreamChunk(done=True)


def test_select_chat_role_routing() -> None:
    assert select_chat_role("Hey FRIDAY how are you?") == "CHAT"
    assert select_chat_role("Audit this endpoint for XSS and SSRF vulnerabilities") == "SECURITY"
    assert select_chat_role("Fix this traceback exception crash") == "DEBUGGER"
    assert select_chat_role("Write pytest unit tests for this module") == "TESTER"
    assert select_chat_role("Design a clean database schema and architecture") == "ARCHITECT"
    assert select_chat_role("Improve the typography and hero section layout") == "DESIGNER"
    assert select_chat_role("Update the README documentation") == "DOCUMENTATION"
    assert select_chat_role("Implement a Python FastAPI endpoint") == "DEVELOPER"
    assert select_chat_role("Compare Redis vs SQLite for caching") == "RESEARCHER"


def test_cold_start_nvidia_ranking_avoids_unresponsive_models(tmp_settings: Settings) -> None:
    from app.database.session import Base
    from app.services.model_ranker import rank_models_for_role, record_model_outcome

    eng, sf = init_db(tmp_settings)
    Base.metadata.create_all(bind=eng)
    models = [
        ModelInfo(provider="nvidia", id="minimaxai/minimax-m3.1-flash", display_name="Minimax", local=False, is_free=True),
        ModelInfo(provider="nvidia", id="nvidia/nemotron-3.5-bolt-e4b", display_name="Bolt", local=False, is_free=True),
        ModelInfo(provider="nvidia", id="google/gemma-3-12b-it", display_name="Gemma", local=False, is_free=True),
        ModelInfo(provider="nvidia", id="nvidia/nemotron-3.5-lightning-30b-a3b", display_name="Lightning", local=False, is_free=True),
        ModelInfo(provider="nvidia", id="poolside/laguna-xs-2.1", display_name="Laguna", local=False, is_free=True),
    ]
    with sf() as db:
        ranked = rank_models_for_role(models, "CHAT", db)
        assert ranked[0].id in {"nvidia/nemotron-3.5-lightning-30b-a3b", "poolside/laguna-xs-2.1"}
        assert ranked[-1].id in {"minimaxai/minimax-m3.1-flash", "nvidia/nemotron-3.5-bolt-e4b", "google/gemma-3-12b-it"}
        # Once a real observation exists, it overrides the cold-start hint
        record_model_outcome(db, "nvidia", "minimaxai/minimax-m3.1-flash", success=True, latency_ms=500)
        reranked = rank_models_for_role(models, "CHAT", db)
        assert reranked[0].id == "minimaxai/minimax-m3.1-flash"


def test_role_auto_failover_on_429(tmp_settings: Settings, tmp_path: Path) -> None:
    _eng, sf = init_db(tmp_settings)
    from app.database.session import Base
    Base.metadata.create_all(bind=_eng)
    db = sf()
    try:
        task = AgentTask(title="Test failover", goal="Check failover", status="planning")
        db.add(task)
        db.commit()
        db.refresh(task)

        ad = _FailFirstThenSucceedAdapter(tmp_settings)
        result = asyncio.run(
            run_supervised_task(
                db,
                tmp_settings,
                {"nvidia": ad},
                task,
                None,
                requested_roles=["ARCHITECT"],
                context_files=[],
                allow_hosted=True,
            )
        )
        assert ad.calls == ["a-first-model", "b-second-model"]
        assert result.status == "complete"
        assert len(result.role_runs) == 1
        assert result.role_runs[0].status == "complete"
        assert result.role_runs[0].model_used == "b-second-model"
    finally:
        db.close()
