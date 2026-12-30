from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agents.roles import detect_edit_conflicts
from app.core.security import (
    SecurityError,
    is_ip_blocked,
    resolve_safe_workspace_path,
    validate_github_repo,
    validate_host_header,
    validate_model_id,
    validate_public_research_url,
)
from app.integrations.extra import git_workspace_status
from app.services.sandbox import _stage_project_copy, render_approved_command


def test_ntfs_trailing_dots_spaces_and_extra_sensitive_blocked(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    for bad in [".env ", ".env.", "id_rsa.", "credentials.json.", ".ssh /config", "prod.env", "infra.tfstate", ".. "]:
        with pytest.raises(SecurityError):
            resolve_safe_workspace_path(root, bad)


def test_cgnat_and_nat64_and_trailing_dot_host_blocked() -> None:
    assert is_ip_blocked("100.64.0.1") is True
    assert is_ip_blocked("::ffff:100.64.0.1") is True
    assert is_ip_blocked("64:ff9b::1") is True
    with pytest.raises(SecurityError):
        validate_public_research_url("http://localhost./secret")
    with pytest.raises(SecurityError):
        validate_public_research_url("http://example.com:99999/")


def test_host_header_rejects_userinfo_and_bad_port() -> None:
    assert not validate_host_header("127.0.0.1:8000@evil.com", "127.0.0.1", False)
    assert not validate_host_header("[::1]:8000@evil.com", "127.0.0.1", False)
    assert not validate_host_header("127.0.0.1:99999", "127.0.0.1", False)
    assert not validate_host_header("127.0.0.1:abc", "127.0.0.1", False)
    assert validate_host_header("[::1]:8000", "127.0.0.1", False)


def test_model_id_and_github_repo_validation() -> None:
    assert validate_model_id("gemini-2.5-flash", gemini=True) == "gemini-2.5-flash"
    with pytest.raises(SecurityError):
        validate_model_id("gemini-2.5-flash?key=leak", gemini=True)
    with pytest.raises(SecurityError):
        validate_model_id("../admin", gemini=True)

    assert validate_github_repo("owner/repo-1") == "owner/repo-1"
    with pytest.raises(ValueError):
        validate_github_repo("owner/repo/actions/secrets")


def test_sandbox_staging_excludes_sensitive_files_and_uses_pull_never(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "app.py").write_text("x = 1", encoding="utf-8")
    (src / "credentials.json").write_text("{}", encoding="utf-8")
    (src / "id_rsa").write_text("secret", encoding="utf-8")
    (src / "prod.env").write_text("K=V", encoding="utf-8")
    (src / ".GIT").mkdir()
    (src / ".GIT" / "config").write_text("bad", encoding="utf-8")

    _stage_project_copy(src, dst)
    assert (dst / "app.py").exists()
    assert not (dst / "credentials.json").exists()
    assert not (dst / "id_rsa").exists()
    assert not (dst / "prod.env").exists()
    assert not (dst / ".GIT").exists()

    from app.core.config import Settings

    cmd = render_approved_command(Settings(), "python_pytest")
    assert "--pull never" in cmd
    assert "<staged-copy>:/workspace:ro" in cmd
    assert "OneDrive" not in cmd


def test_git_file_redirect_rejected(tmp_path: Path) -> None:
    ws = tmp_path / "fake_git"
    ws.mkdir()
    (ws / ".git").write_text("gitdir: C:/Windows/System32", encoding="utf-8")
    res = git_workspace_status(ws)
    assert res["is_git_repo"] is False


def test_conflict_detection_handles_double_slashes_and_trailing_dots() -> None:
    conflicts = detect_edit_conflicts(
        [
            {"path": "src//app.py", "role": "DEVELOPER"},
            {"path": "SRC\\app.py.", "role": "SECURITY"},
        ]
    )
    assert len(conflicts) == 1
    assert conflicts[0]["path"] == "src/app.py"


def test_sandbox_approval_consumed_single_use(client: TestClient, tmp_path: Path) -> None:
    ws = tmp_path / "sb2"
    ws.mkdir()
    (ws / "a.py").write_text("x=1", encoding="utf-8")
    client.post("/api/v1/projects", json={"name": "SB2", "root_path": str(ws)})
    req = client.post("/api/v1/sandbox/request", json={"action_key": "python_pytest"}).json()
    client.post(f"/api/v1/approvals/{req['approval_id']}/decide", json={"decision": "approve"})

    first = client.post(f"/api/v1/sandbox/runs/{req['run_id']}/execute")
    assert first.status_code == 200
    assert first.json()["status"] == "unavailable"

    # Re-executing with same consumed approval MUST be rejected (409)
    second = client.post(f"/api/v1/sandbox/runs/{req['run_id']}/execute")
    assert second.status_code == 409
