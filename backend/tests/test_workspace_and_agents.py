from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.agents.roles import detect_edit_conflicts
from app.core.config import Settings
from app.services.sandbox import render_approved_command, run_sandboxed_action


def test_workspace_read_write_stale_hash_and_blocking(client: TestClient, tmp_path: Path) -> None:
    ws = tmp_path / "demo_proj"
    ws.mkdir()
    (ws / "hello.py").write_text("print('hi')\n", encoding="utf-8")
    (ws / ".env").write_text("SECRET=nope\n", encoding="utf-8")

    p = client.post("/api/v1/projects", json={"name": "Demo", "root_path": str(ws)})
    assert p.status_code == 201

    tree = client.get("/api/v1/workspace/tree").json()["entries"]
    names = [e["name"] for e in tree]
    assert "hello.py" in names
    assert ".env" not in names

    # Blocked traversal & sensitive file
    assert client.get("/api/v1/workspace/file?path=.env").status_code == 403
    assert client.get("/api/v1/workspace/file?path=../evil.txt").status_code == 403

    # Read + valid save + stale-hash rejection
    f = client.get("/api/v1/workspace/file?path=hello.py").json()
    saved = client.put(
        "/api/v1/workspace/file",
        json={"path": "hello.py", "content": "print('updated')\n", "expected_sha256": f["sha256"], "reason": "test"},
    )
    assert saved.status_code == 200
    assert saved.json()["sha256"] != f["sha256"]

    stale = client.put(
        "/api/v1/workspace/file",
        json={"path": "hello.py", "content": "print('stale')\n", "expected_sha256": f["sha256"], "reason": "stale"},
    )
    assert stale.status_code == 409


def test_sandbox_denied_by_default_and_no_host_fallback(client: TestClient, tmp_settings: Settings, tmp_path: Path) -> None:
    ws = tmp_path / "sb"
    ws.mkdir()
    (ws / "a.py").write_text("x=1", encoding="utf-8")
    client.post("/api/v1/projects", json={"name": "SB", "root_path": str(ws)})

    bad = client.post("/api/v1/sandbox/request", json={"action_key": "rm_rf_everything"})
    assert bad.status_code == 400

    req = client.post("/api/v1/sandbox/request", json={"action_key": "python_pytest"})
    assert req.status_code == 201
    run_id = req.json()["run_id"]
    approval_id = req.json()["approval_id"]

    # Executing without approval must be forbidden
    assert client.post(f"/api/v1/sandbox/runs/{run_id}/execute").status_code == 403

    # After approval, still fails closed / unavailable when sandbox disabled (never falls back to host)
    client.post(f"/api/v1/approvals/{approval_id}/decide", json={"decision": "approve"})
    res = client.post(f"/api/v1/sandbox/runs/{run_id}/execute")
    assert res.status_code == 200
    assert res.json()["status"] == "unavailable"
    assert "disabled" in res.json()["stderr"].lower()

    cmd = render_approved_command(tmp_settings, "python_pytest")
    assert "--network none" in cmd and "--cap-drop ALL" in cmd
    direct = run_sandboxed_action(tmp_settings, ws, "python_pytest")
    assert direct.status == "unavailable"


def test_conflict_detection_between_roles() -> None:
    conflicts = detect_edit_conflicts(
        [
            {"path": "app/main.py", "role": "DEVELOPER"},
            {"path": "APP/MAIN.PY", "role": "SECURITY"},
            {"path": "README.md", "role": "DOCUMENTATION"},
        ]
    )
    assert len(conflicts) == 1
    assert conflicts[0]["path"] == "app/main.py"


def test_research_unconfigured_is_honest(client: TestClient) -> None:
    r = client.post("/api/v1/research", json={"query": "FastAPI security best practices"})
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "unconfigured"
    assert body["sources"] == []

    md = client.get(f"/api/v1/research/{body['id']}/export?format=md")
    assert md.status_code == 200
    assert "No sources were retrieved" in md.text

    pdf = client.get(f"/api/v1/research/{body['id']}/export?format=pdf")
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")


def test_media_and_integrations_honestly_disabled(client: TestClient) -> None:
    mj = client.post("/api/v1/media/jobs", json={"kind": "image", "prompt": "cute jelly robot"})
    assert mj.status_code == 201
    assert mj.json()["status"] == "disabled"

    ints = client.get("/api/v1/integrations/status").json()
    assert all(i["status"] in {"not_configured", "disabled"} for i in ints)
