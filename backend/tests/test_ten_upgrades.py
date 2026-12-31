from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.services.auth_vault import (
    hash_password,
    sign_session_cookie,
    vault_available,
    verify_password,
    verify_session_cookie,
)
from app.services.benchmark import grade_task
from app.services.cloud_sandbox import get_cloud_sandbox_status
from app.services.memory import extract_remember_fact


def test_benchmark_graders_deterministic() -> None:
    ok_j, sc_j, _ = grade_task("json_strict", '{"sum": 42, "status": "ok", "items": ["a", "b"]}')
    assert ok_j and sc_j == 1.0
    bad_j, _, _ = grade_task("json_strict", '{"sum": 41}')
    assert not bad_j

    ok_l, _, _ = grade_task("logic_trap", "Let x be the ball.\n2x+100=110\n5")
    assert ok_l
    bad_l, _, _ = grade_task("logic_trap", "10")
    assert not bad_l

    ok_c, _, _ = grade_task(
        "coding_fn",
        "```python\ndef is_palindrome(s: str) -> bool:\n    t = ''.join(c.lower() for c in s if c.isalnum())\n    return t == t[::-1]\n```",
    )
    assert ok_c
    bad_c, _, _ = grade_task("coding_fn", "def is_palindrome(:\n  pass")
    assert not bad_c

    ok_q, _, _ = grade_task("concise_qa", "GET\nPUT\nDELETE")
    assert ok_q


def test_memory_cue_extraction_and_crud_isolation(client: TestClient) -> None:
    assert extract_remember_fact("Remember that I use strict TypeScript.") == "I use strict TypeScript"
    assert extract_remember_fact("hello there") is None

    r = client.post(
        "/api/v1/memory",
        json={"content": "User prefers concise explanations and pytest", "category": "preference"},
        headers={"Cookie": "nexora_visitor_id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
    )
    assert r.status_code == 201
    mid = r.json()["id"]

    # Same visitor sees it
    found = client.get(
        "/api/v1/memory?q=concise",
        headers={"Cookie": "nexora_visitor_id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
    )
    assert found.status_code == 200
    assert any(x["id"] == mid for x in found.json())

    # Different visitor CANNOT see or delete it
    other = client.get(
        "/api/v1/memory?q=concise",
        headers={"Cookie": "nexora_visitor_id=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
    )
    assert other.status_code == 200
    assert other.json() == []
    d_other = client.delete(
        f"/api/v1/memory/{mid}",
        headers={"Cookie": "nexora_visitor_id=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
    )
    assert d_other.status_code == 404


def test_cloud_sandbox_fail_closed(client: TestClient) -> None:
    st = get_cloud_sandbox_status(Settings(e2b_api_key="", cloud_sandbox_url="", cloud_sandbox_api_key=""))
    assert not st.configured
    # Missing explicit confirm rejected
    r_no_confirm = client.post("/api/v1/sandbox/cloud/run", json={"language": "python", "code": "print(1)"})
    assert r_no_confirm.status_code == 400
    # With confirm, still fail-closed unavailable when unconfigured
    r_unconf = client.post(
        "/api/v1/sandbox/cloud/run",
        json={"language": "python", "code": "print(1)", "confirm_execution": True},
    )
    assert r_unconf.status_code == 200
    assert r_unconf.json()["status"] == "unavailable"


def test_auth_scrypt_and_signed_cookie_and_vault_honesty(client: TestClient) -> None:
    h = hash_password("strong-pass-1234")
    assert verify_password("strong-pass-1234", h)
    assert not verify_password("wrong", h)

    cfg = Settings(nexora_key_secret="test-secret-key-long-enough-123")
    tok = sign_session_cookie("u123", cfg)
    assert tok is not None
    assert verify_session_cookie(tok, cfg) == "u123"
    assert verify_session_cookie(tok + "x", cfg) is None

    ok, _reason = vault_available(Settings(nexora_key_secret=""))
    assert not ok

    # Register & login flow works without blocking guest mode
    r_stat = client.get("/api/v1/auth/status")
    assert r_stat.status_code == 200
    assert r_stat.json()["signed_in"] is False


def test_request_scoped_byok_secrets_override_and_reset() -> None:
    from app.core.secrets import get_secret, use_request_secrets

    cfg = Settings(nvidia_api_key="server-key-placeholder")
    assert get_secret("nvidia", cfg)[0] == "server-key-placeholder"
    with use_request_secrets({"nvidia": "user-byok-key"}):
        assert get_secret("nvidia", cfg)[0] == "user-byok-key"
    # Always resets cleanly after request scope exits
    assert get_secret("nvidia", cfg)[0] == "server-key-placeholder"
