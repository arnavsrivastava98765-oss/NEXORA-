from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.database.session import build_engine, ensure_owner_columns, get_db, init_db
from app.main import create_app


def _make_client(tmp_path: Path, monkeypatch) -> TestClient:
    db_file = tmp_path / "iso.sqlite3"
    cfg = Settings(
        nexora_env="test",
        nexora_data_dir=str(tmp_path),
        nexora_database_url=f"sqlite:///{db_file.as_posix()}",
    )
    eng, sf = init_db(cfg)
    from app.database.session import Base
    from app.models import entities  # noqa: F401

    Base.metadata.create_all(bind=eng)
    app = create_app(cfg)
    app.dependency_overrides[get_settings] = lambda: cfg

    def _override_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def test_visitors_cannot_see_search_edit_delete_or_purge_each_others_data(tmp_path: Path, monkeypatch) -> None:
    vid_a = "a" * 32
    vid_b = "b" * 32
    c = _make_client(tmp_path, monkeypatch)

    # Friend A creates a private conversation, research run, and media job
    c.cookies.set("nexora_visitor_id", vid_a)
    r_conv = c.post("/api/v1/conversations", json={"title": "Arnav Secret Chat"})
    assert r_conv.status_code == 201
    conv_a = r_conv.json()["id"]

    r_res = c.post("/api/v1/research", json={"query": "private search alpha"})
    assert r_res.status_code == 201
    run_a = r_res.json()["id"]

    r_med = c.post("/api/v1/media/jobs", json={"kind": "image", "prompt": "secret prompt"})
    assert r_med.status_code == 201

    # Switch browser cookie to Friend B
    c.cookies.clear()
    c.cookies.set("nexora_visitor_id", vid_b)
    assert c.get("/api/v1/conversations").json() == []
    assert c.get("/api/v1/conversations?q=Secret").json() == []
    assert c.get(f"/api/v1/conversations/{conv_a}").status_code == 404
    assert c.patch(f"/api/v1/conversations/{conv_a}", json={"title": "hijack"}).status_code == 404
    assert c.delete(f"/api/v1/conversations/{conv_a}").status_code == 404
    assert c.post(f"/api/v1/conversations/{conv_a}/stream", json={"content": "peek"}).status_code == 404
    assert c.get("/api/v1/research").json() == []
    assert c.get(f"/api/v1/research/{run_a}/export?format=md").status_code == 404
    assert c.get("/api/v1/media/jobs").json() == []

    # Friend B exporting or purging only affects Friend B
    exp_b = c.get("/api/v1/data/export").json()
    assert exp_b["conversations"] == []
    assert exp_b["research_count"] == 0
    assert c.delete("/api/v1/data/conversations").json()["deleted_conversations"] == 0

    # Friend A's data is completely intact
    c.cookies.clear()
    c.cookies.set("nexora_visitor_id", vid_a)
    assert [x["id"] for x in c.get("/api/v1/conversations").json()] == [conv_a]
    assert [x["id"] for x in c.get("/api/v1/research").json()] == [run_a]
    assert len(c.get("/api/v1/media/jobs").json()) == 1


def test_vercel_mode_mints_secure_httponly_cookie_and_hides_local_rows(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("VERCEL", "1")
    db_file = tmp_path / "cloud.sqlite3"
    cfg = Settings(
        nexora_env="test",
        nexora_data_dir=str(tmp_path),
        nexora_database_url=f"sqlite:///{db_file.as_posix()}",
    )
    eng, sf = init_db(cfg)
    from app.database.session import Base
    from app.models.entities import Conversation

    Base.metadata.create_all(bind=eng)
    with sf() as db:
        db.add(Conversation(owner_id="local", title="Pre-fix shared chat"))
        db.commit()

    app = create_app(cfg)
    app.dependency_overrides[get_settings] = lambda: cfg

    def _override_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)
    r = client.get("/api/v1/session")
    assert r.status_code == 200
    set_cookie = r.headers.get("set-cookie", "").lower()
    assert "nexora_visitor_id=" in set_cookie
    assert "httponly" in set_cookie
    assert "secure" in set_cookie
    assert "samesite=lax" in set_cookie
    # Cloud visitor must NOT see pre-fix "local" shared rows
    assert client.get("/api/v1/conversations").json() == []


def test_ensure_owner_columns_upgrades_legacy_tables(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy.sqlite3"
    eng = build_engine(f"sqlite:///{db_file.as_posix()}")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE conversations (id VARCHAR(32) PRIMARY KEY, title VARCHAR(200))"))
        conn.execute(text("INSERT INTO conversations (id, title) VALUES ('old1', 'Old Chat')"))
    ensure_owner_columns(eng)
    ensure_owner_columns(eng)  # idempotent
    with eng.connect() as conn:
        row = conn.execute(text("SELECT id, owner_id FROM conversations WHERE id='old1'")).fetchone()
    assert row is not None and row[1] == "local"
    eng.dispose()
