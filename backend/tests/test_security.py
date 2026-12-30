from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.logging import RedactingJsonFormatter, redact_string
from app.core.security import (
    SecurityError,
    resolve_safe_workspace_path,
    validate_host_header,
    validate_public_research_url,
    validate_remote_provider_url,
)
from app.integrations.research import SourceRecord, validate_citations_against_sources


def test_public_bind_fails_closed() -> None:
    cfg = Settings(nexora_env="development", nexora_host="0.0.0.0", nexora_allow_public_bind=False)
    with pytest.raises(RuntimeError):
        cfg.validate_startup_safety()

    cfg_short = Settings(nexora_env="development", nexora_host="0.0.0.0", nexora_allow_public_bind=True, nexora_auth_token="short")
    with pytest.raises(RuntimeError):
        cfg_short.validate_startup_safety()


def test_host_header_rebinding_defense() -> None:
    assert validate_host_header("127.0.0.1:8000", "127.0.0.1", False)
    assert validate_host_header("localhost:5173", "127.0.0.1", False)
    assert not validate_host_header("evil.com", "127.0.0.1", False)
    assert not validate_host_header(None, "127.0.0.1", False)


def test_provider_url_requires_https_remotely() -> None:
    assert validate_remote_provider_url("https://api.openai.com/v1") == "https://api.openai.com/v1"
    with pytest.raises(SecurityError):
        validate_remote_provider_url("http://api.openai.com/v1")
    assert validate_remote_provider_url("http://127.0.0.1:11434", allow_loopback_http=True) == "http://127.0.0.1:11434"
    with pytest.raises(SecurityError):
        validate_remote_provider_url("http://user:pass@127.0.0.1:11434", allow_loopback_http=True)


def test_path_traversal_and_sensitive_files_blocked(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    (root / "ok.py").write_text("x = 1", encoding="utf-8")
    assert resolve_safe_workspace_path(root, "ok.py", must_exist=True) == (root / "ok.py").resolve()

    for bad in [
        "../secret.txt",
        "sub/../../secret.txt",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "foo.txt::$DATA",
        "CON",
        "NUL.txt",
        ".env",
        ".ENV",
        ".env.local",
        "keys/server.pem",
        ".git/config",
        "data/nexora.db",
    ]:
        with pytest.raises(SecurityError, match="."):
            resolve_safe_workspace_path(root, bad)


def test_ssrf_blocks_private_loopback_and_ipv4_mapped() -> None:
    for url in [
        "http://127.0.0.1/admin",
        "http://localhost/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "file:///etc/passwd",
        "http://metadata.google.internal/",
    ]:
        with pytest.raises(SecurityError):
            validate_public_research_url(url)


def test_citation_validation_rejects_fabricated_urls() -> None:
    srcs = [SourceRecord(url="https://example.org/a", title="A", excerpt="fact", fetched_status="fetched", retrieved_at="2026-01-01")]
    res = validate_citations_against_sources(["https://example.org/a", "https://fake.example/invented"], srcs)
    assert res["valid"] == ["https://example.org/a"]
    assert res["rejected"] == ["https://fake.example/invented"]


def test_secret_redaction_in_logs() -> None:
    fake_sk = "sk-" + "a" * 32
    fake_gh = "ghp_" + "b" * 36
    assert "[REDACTED]" in redact_string(f"key={fake_sk}")
    assert fake_sk not in redact_string(f"key={fake_sk}")
    assert fake_gh not in redact_string(f"tok={fake_gh}")

    fmt = RedactingJsonFormatter(redact_messages=True)
    rec = logging.LogRecord("test", logging.INFO, __file__, 1, f"leak {fake_sk}", (), None)
    rec.extra_data = {"api_key": "supersecretvalue", "content": "private user text"}
    parsed = json.loads(fmt.format(rec))
    assert fake_sk not in parsed["msg"]
    assert parsed["data"]["api_key"] == "[REDACTED]"
    assert parsed["data"]["content"] == "[MESSAGE_REDACTED]"
