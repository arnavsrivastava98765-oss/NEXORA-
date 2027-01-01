from __future__ import annotations

import json

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.integrations.providers import (
    AnthropicAdapter,
    ChatPayload,
    GeminiAdapter,
    OllamaAdapter,
    OpenRouterAdapter,
)


def test_signature_personality_blends_all_traits(client: TestClient) -> None:
    from app.services.personalities import build_system_prompt

    r = client.get("/api/v1/personalities")
    assert r.status_code == 200
    sig = next(p for p in r.json() if p["id"] == "signature")
    assert "All Traits" in sig["label"]
    prompt = build_system_prompt("signature")
    for trait in ("executive", "first principles", "playful", "sassy", "flirty", "Sir"):
        assert trait.lower() in prompt.lower()
    seen_directives: set[str] = set()
    for p in r.json():
        bp = build_system_prompt(p["id"])
        assert f"ACTIVE VOICE REMINDER ({p['label'].upper()})" in bp
        assert "no facial reactions" in bp.lower()
        assert "short" in bp.lower()
        seen_directives.add(bp)
    assert len(seen_directives) == 8


def test_health_and_session(client: TestClient) -> None:
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["sandbox_available"] is False

    s = client.get("/api/v1/session")
    assert s.status_code == 200
    assert s.json()["csrf_token"]
    assert s.json()["sandbox"]["available"] is False


def test_conversations_crud_search_delete(client: TestClient) -> None:
    c = client.post("/api/v1/conversations", json={"title": "Quantum Notes", "personality": "genius"})
    assert c.status_code == 201
    cid = c.json()["id"]

    listed = client.get("/api/v1/conversations")
    assert any(x["id"] == cid for x in listed.json())

    found = client.get("/api/v1/conversations?q=Quantum")
    assert len(found.json()) == 1

    patched = client.patch(f"/api/v1/conversations/{cid}", json={"title": "Renamed Notes"})
    assert patched.json()["title"] == "Renamed Notes"

    deleted = client.delete(f"/api/v1/conversations/{cid}")
    assert deleted.json()["deleted"] is True
    assert client.get(f"/api/v1/conversations/{cid}").status_code == 404


def test_providers_never_leak_secrets_and_report_untested(client: TestClient) -> None:
    r = client.get("/api/v1/providers")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 13
    raw = json.dumps(data).lower()
    assert "api_key" not in raw
    by_id = {p["id"]: p for p in data}
    assert by_id["nvidia"]["verification_status"] == "not_configured"
    assert by_id["groq"]["verification_status"] == "not_configured"
    assert by_id["gemini_cloud"]["verification_status"] == "not_configured"
    assert by_id["sarvam"]["verification_status"] == "not_configured"
    assert by_id["apinex"]["verification_status"] == "not_configured"
    assert by_id["deepseek"]["verification_status"] == "not_configured"
    assert by_id["cloudflare"]["verification_status"] == "not_configured"
    assert by_id["openrouter"]["supports_oauth_pkce"] is True
    assert by_id["ollama"]["verification_status"] == "untested"
    assert by_id["openai"]["verification_status"] == "not_configured"


@respx.mock
@pytest.mark.asyncio
async def test_groq_sarvam_apinex_exact_vercel_aliases(
    tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.integrations.providers import ApinexAdapter, GroqAdapter, SarvamAdapter

    monkeypatch.setenv("GROQ_API_KEYS", '"gsk_test_plural_12345"')
    monkeypatch.setenv("SARVAM_AI_KEYS", "sk_sarvam_plural_123")
    monkeypatch.setenv("APINEX_KEYS", "sk-apx-plural-123")
    assert GroqAdapter(tmp_settings).status().configured is True
    assert SarvamAdapter(tmp_settings).status().configured is True
    assert ApinexAdapter(tmp_settings).status().configured is True


@respx.mock
@pytest.mark.asyncio
async def test_groq_aliases_quote_stripping_and_max_completion_tokens(
    tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.integrations.providers import GroqAdapter

    monkeypatch.setenv("GROQCLOUD_API_KEY", '"gsk_test_quoted_12345"')
    adapter = GroqAdapter(tmp_settings)
    st = adapter.status()
    assert st.configured is True
    assert st.secret_source == "env"

    route_models = respx.get("https://api.groq.com/openai/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={"data": [{"id": "openai/gpt-oss-120b"}, {"id": "whisper-large-v3"}]},
        )
    )
    models = await adapter.list_models()
    assert [m.id for m in models] == ["openai/gpt-oss-120b"]
    assert route_models.calls[0].request.headers["authorization"] == "Bearer gsk_test_quoted_12345"

    sse = (
        'data: {"choices":[{"delta":{"content":"OK"}}]}\n\n'
        "data: [DONE]\n\n"
    )
    route_chat = respx.post("https://api.groq.com/openai/v1/chat/completions").mock(
        return_value=httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
    )
    chunks = [
        c
        async for c in adapter.stream_chat(
            ChatPayload(model="openai/gpt-oss-120b", messages=[{"role": "user", "content": "hi"}], max_tokens=256)
        )
    ]
    assert "".join(c.delta for c in chunks) == "OK"
    sent_body = json.loads(route_chat.calls[0].request.content.decode("utf-8"))
    assert "max_tokens" not in sent_body
    assert sent_body["max_completion_tokens"] == 2048


@respx.mock
@pytest.mark.asyncio
async def test_ollama_streaming_parser(tmp_settings: Settings) -> None:
    ndjson = (
        json.dumps({"message": {"content": "Hello "}, "done": False}) + "\n"
        + json.dumps({"message": {"content": "Sir."}, "done": True, "prompt_eval_count": 10, "eval_count": 4}) + "\n"
    )
    respx.post("http://127.0.0.1:11434/api/chat").mock(return_value=httpx.Response(200, text=ndjson))
    adapter = OllamaAdapter(tmp_settings)
    chunks = [c async for c in adapter.stream_chat(ChatPayload(model="qwen2.5-coder:7b", messages=[{"role": "user", "content": "hi"}]))]
    assert "".join(c.delta for c in chunks) == "Hello Sir."
    done = [c for c in chunks if c.done][-1]
    assert done.usage is not None and done.usage.total_tokens == 14


@respx.mock
@pytest.mark.asyncio
async def test_openrouter_models_and_error_normalization(tmp_settings: Settings) -> None:
    cfg = tmp_settings.model_copy(update={"openrouter_api_key": "sk-or-v1-" + "x" * 30})
    respx.get("https://openrouter.ai/api/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "demo/free-model:free",
                        "name": "Demo Free",
                        "context_length": 128000,
                        "pricing": {"prompt": "0", "completion": "0"},
                        "supported_parameters": ["tools"],
                    }
                ]
            },
        )
    )
    adapter = OpenRouterAdapter(cfg)
    models = await adapter.list_models()
    assert len(models) == 1
    assert models[0].is_free is True
    assert models[0].supports_tools is True

    respx.post("https://openrouter.ai/api/v1/chat/completions").mock(return_value=httpx.Response(429, text="rate limited"))
    with pytest.raises(Exception, match="429"):
        _ = [c async for c in adapter.stream_chat(ChatPayload(model="demo/free-model:free", messages=[{"role": "user", "content": "hi"}]))]


@respx.mock
@pytest.mark.asyncio
async def test_anthropic_and_gemini_sse_parsing(tmp_settings: Settings) -> None:
    cfg = tmp_settings.model_copy(update={"anthropic_api_key": "sk-ant-" + "z" * 24, "gemini_api_key": "AIza" + "k" * 35})
    ant_sse = (
        'data: {"type":"message_start","message":{"usage":{"input_tokens":12}}}\n\n'
        'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Ready, Sir."}}\n\n'
        'data: {"type":"message_delta","usage":{"output_tokens":5}}\n\n'
        'data: {"type":"message_stop"}\n\n'
    )
    respx.post("https://api.anthropic.com/v1/messages").mock(return_value=httpx.Response(200, text=ant_sse))
    chunks = [c async for c in AnthropicAdapter(cfg).stream_chat(ChatPayload(model="claude-test", messages=[{"role": "user", "content": "hi"}]))]
    assert "".join(c.delta for c in chunks) == "Ready, Sir."
    assert chunks[-1].usage is not None and chunks[-1].usage.total_tokens == 17

    gem_sse = (
        'data: {"candidates":[{"content":{"parts":[{"text":"All systems online."}]}}],"usageMetadata":{"promptTokenCount":8,"candidatesTokenCount":4,"totalTokenCount":12}}\n\n'
    )
    respx.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-test:streamGenerateContent?alt=sse").mock(
        return_value=httpx.Response(200, text=gem_sse)
    )
    gchunks = [c async for c in GeminiAdapter(cfg).stream_chat(ChatPayload(model="gemini-test", messages=[{"role": "user", "content": "status"}]))]
    assert "".join(c.delta for c in gchunks) == "All systems online."
    assert gchunks[-1].usage is not None and gchunks[-1].usage.total_tokens == 12


def test_chat_stream_request_performance_modes():
    from pydantic import ValidationError

    from app.api.routes import ChatStreamRequest

    for mode in ("normal", "efficient", "ultra"):
        req = ChatStreamRequest(content="Hello FRIDAY", performance_mode=mode)
        assert req.performance_mode == mode
    assert ChatStreamRequest(content="Default").performance_mode == "normal"

    try:
        ChatStreamRequest(content="Bad", performance_mode="turbo")  # type: ignore[arg-type]
        raise AssertionError("Expected ValidationError for invalid performance_mode")
    except ValidationError:
        pass
