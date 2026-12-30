from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.database.session import Base, init_db
from app.main import create_app
from app.models import entities  # noqa: F401


@pytest.fixture()
def tmp_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    # Clear provider env vars so tests stay hermetic and never touch real keys
    for key in [
        "NVIDIA_API_KEY", "GROQ_API_KEY", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID",
        "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY", "CUSTOM_OPENAI_API_KEY", "BRAVE_SEARCH_API_KEY",
        "GITHUB_TOKEN", "VERCEL_TOKEN", "NETLIFY_TOKEN", "VIDEO_PROVIDER_API_KEY",
    ]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("app.core.secrets._keyring_module", lambda: None)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return Settings(
        nexora_env="test",
        nexora_data_dir=str(data_dir),
        nexora_database_url=f"sqlite:///{(data_dir / 'test.db').as_posix()}",
        nexora_sandbox_enabled=False,
        ollama_base_url="http://127.0.0.1:11434",
        openrouter_api_key="",
        openai_api_key="",
        anthropic_api_key="",
        gemini_api_key="",
    )


@pytest.fixture()
def client(tmp_settings: Settings) -> Generator[TestClient, None, None]:
    engine, _sf = init_db(tmp_settings)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    app = create_app(tmp_settings)
    app.dependency_overrides[get_settings] = lambda: tmp_settings
    with TestClient(app) as tc:
        yield tc
