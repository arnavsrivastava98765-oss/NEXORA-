from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})


def default_data_dir() -> Path:
    """Place mutable local DB/backups outside OneDrive on Windows; use /tmp on Vercel serverless."""
    if os.environ.get("VERCEL") == "1":
        return Path("/tmp/nexora")
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "Nexora"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "nexora"
    return Path.home() / ".local" / "share" / "nexora"


def _normalize_db_url(raw: str) -> str:
    url = raw.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[3] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    nexora_env: Literal["development", "production", "test"] = "development"
    nexora_host: str = "127.0.0.1"
    nexora_port: int = Field(default=8000, ge=1, le=65535)
    nexora_frontend_origin: str = "http://127.0.0.1:5173"
    nexora_allow_public_bind: bool = False
    nexora_auth_token: str = ""
    nexora_log_level: str = "INFO"
    nexora_log_redact_messages: bool = True

    nexora_data_dir: str = ""
    nexora_database_url: str = ""
    nexora_default_workspace: str = ""

    # Provider endpoints (secrets resolved via core.secrets, never exposed via API)
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_allow_remote: bool = False

    nvidia_api_key: str = ""
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"

    groq_api_key: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"

    cloudflare_api_token: str = ""
    cloudflare_account_id: str = ""

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_app_name: str = "NEXORA FRIDAY Edition"
    openrouter_site_url: str = "http://127.0.0.1:5173"

    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"

    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_api_version: str = "2023-06-01"

    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    gemini_cloud_api_key: str = ""
    gemini_cloud_base_url: str = "https://aiplatform.googleapis.com/v1/publishers/google"

    sarvam_api_key: str = ""
    sarvam_base_url: str = "https://api.sarvam.ai/v2"

    apinex_api_key: str = ""
    apinex_base_url: str = "https://api.apinex.bond/v1"

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"

    custom_openai_name: str = "Custom OpenAI-Compatible"
    custom_openai_base_url: str = ""
    custom_openai_api_key: str = ""
    custom_openai_allow_loopback_http: bool = True

    # Operational bounds
    nexora_provider_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)
    nexora_provider_max_retries: int = Field(default=2, ge=0, le=5)
    nexora_max_attachment_bytes: int = Field(default=2_097_152, ge=1024, le=10_485_760)
    nexora_max_file_read_bytes: int = Field(default=1_048_576, ge=1024, le=5_242_880)
    nexora_max_context_messages: int = Field(default=40, ge=4, le=200)

    # Docker sandbox execution (disabled by default — never falls back to host shell)
    nexora_sandbox_enabled: bool = False
    nexora_sandbox_image: str = "python:3.13-slim"
    nexora_sandbox_node_image: str = "node:22-slim"
    nexora_sandbox_timeout_seconds: int = Field(default=60, ge=5, le=300)
    nexora_sandbox_memory_limit: str = "512m"
    nexora_sandbox_cpus: float = Field(default=1.0, ge=0.25, le=4.0)
    nexora_sandbox_max_output_bytes: int = Field(default=65_536, ge=4096, le=1_048_576)

    # Web research
    searxng_base_url: str = ""
    brave_search_api_key: str = ""
    nexora_research_timeout_seconds: float = Field(default=15.0, ge=3.0, le=60.0)
    nexora_research_max_bytes: int = Field(default=1_048_576, ge=16_384, le=5_242_880)

    # Media generation (optional)
    openai_image_model: str = "gpt-image-1"
    video_provider_endpoint: str = ""
    video_provider_api_key: str = ""

    # Cloud code sandbox (optional; fail-closed, never falls back to host shell)
    e2b_api_key: str = ""
    cloud_sandbox_url: str = ""
    cloud_sandbox_api_key: str = ""

    # Optional accounts & encrypted per-user BYOK secret vault (Fernet key derivation secret)
    nexora_key_secret: str = ""

    # Optional integrations
    github_token: str = ""
    github_default_repo: str = ""
    vercel_token: str = ""
    netlify_token: str = ""
    nexora_mcp_servers_json: str = "[]"

    @property
    def data_dir_path(self) -> Path:
        base = Path(self.nexora_data_dir).expanduser() if self.nexora_data_dir else default_data_dir()
        base.mkdir(parents=True, exist_ok=True)
        return base

    @property
    def is_vercel(self) -> bool:
        return os.environ.get("VERCEL") == "1"

    @property
    def resolved_database_url(self) -> str:
        for candidate in (
            self.nexora_database_url,
            os.environ.get("POSTGRES_URL", ""),
            os.environ.get("DATABASE_URL", ""),
        ):
            if candidate and candidate.strip():
                return _normalize_db_url(candidate)
        db_file = self.data_dir_path / "nexora.db"
        return f"sqlite:///{db_file.as_posix()}"

    @property
    def backup_dir_path(self) -> Path:
        p = self.data_dir_path / "revisions"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def is_loopback_host(self) -> bool:
        return self.nexora_host.strip().lower() in LOOPBACK_HOSTS

    def validate_startup_safety(self) -> None:
        """Fail closed if configured to bind off loopback without explicit opt-in and auth."""
        if self.is_vercel:
            return
        if not self.is_loopback_host:
            if not self.nexora_allow_public_bind or len(self.nexora_auth_token.strip()) < 24:
                raise RuntimeError(
                    "Refusing to bind NEXORA to a non-loopback host "
                    f"({self.nexora_host!r}) without NEXORA_ALLOW_PUBLIC_BIND=true "
                    "and a strong NEXORA_AUTH_TOKEN (>= 24 characters)."
                )

    @property
    def allowed_origins(self) -> list[str]:
        from urllib.parse import urlparse, urlunparse

        base = self.nexora_frontend_origin.rstrip("/")
        origins = {base}
        for env_key in ("VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL"):
            host_val = os.environ.get(env_key, "").strip().rstrip("/")
            if host_val:
                origins.add(host_val if host_val.startswith("https://") else f"https://{host_val}")
        if self.nexora_env == "development":
            parsed = urlparse(base)
            host = (parsed.hostname or "").lower()
            port_part = f":{parsed.port}" if parsed.port else ""
            if host == "127.0.0.1":
                origins.add(urlunparse(parsed._replace(netloc=f"localhost{port_part}")).rstrip("/"))
            elif host == "localhost":
                origins.add(urlunparse(parsed._replace(netloc=f"127.0.0.1{port_part}")).rstrip("/"))
        return sorted(origins)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
