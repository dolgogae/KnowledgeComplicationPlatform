from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="KCP_",
        extra="ignore",
    )

    environment: str = "development"
    database_url: str = "postgresql+asyncpg://group_brain:group_brain@localhost:5432/group_brain"
    database_url_file: Path | None = None
    log_level: str = "INFO"
    demo_mode: bool = False
    object_store_path: str = "/var/lib/group-brain/objects"
    provider_workspace_path: str = "/var/lib/group-brain/providers"
    github_client_id: str | None = None
    github_client_id_file: Path | None = None
    github_client_secret: str | None = None
    github_client_secret_file: Path | None = None
    github_callback_url: str = "http://localhost:8000/v1/auth/github/callback"
    web_base_url: str = "http://localhost:3000"
    session_cookie_name: str = "gb_session"
    session_cookie_secure: bool = True
    session_ttl_seconds: int = 60 * 60 * 24 * 7
    oauth_state_ttl_seconds: int = 10 * 60
    ai_provider: Literal["fake", "openai"] = "fake"
    openai_api_key: SecretStr | None = None
    openai_api_key_file: Path | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-5.6-luna"
    embedding_model: str = "text-embedding-3-small"
    provider_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    mcp_startup_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    mcp_query_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    mcp_benchmark_timeout_seconds: float = Field(default=300.0, gt=0, le=600)
    compile_concurrency: int = Field(default=1, ge=1, le=4)
    worker_poll_seconds: float = Field(default=1.0, gt=0, le=30)
    worker_stale_seconds: int = Field(default=300, ge=300, le=86_400)
    compiler_embedding_batch_size: int = Field(default=64, ge=1, le=256)
    compiler_embedding_max_chars: int = Field(default=6_000, ge=1_000, le=100_000)
    mcp_node_runtime_root: Path = Path("/opt/group-brain/providers/npm-runtime")
    mcp_node_executable: Path = Path("/usr/local/bin/node")
    mcp_lock_path: Path | None = None
    mcp_obsidian_binary: Path = Path("/opt/group-brain/providers/bin/obsidian-mcp")
    mcp_arrowhead_binary: Path = Path("/opt/group-brain/providers/bin/arrowhead")
    mcp_arrowhead_daemon_binary: Path = Path("/opt/group-brain/providers/bin/arrowheadd")
    mcp_arrowhead_daemon_sha256: str | None = None

    @model_validator(mode="after")
    def read_secret_files_and_enforce_production(self) -> "Settings":
        if self.database_url_file is not None:
            database_url = _read_secret_file(self.database_url_file, "database URL")
            if database_url is None:
                raise ValueError("database URL secret must not be empty")
            self.database_url = database_url
        if self.github_client_id_file is not None:
            self.github_client_id = _read_secret_file(
                self.github_client_id_file, "GitHub client ID"
            )
        if self.github_client_secret_file is not None:
            self.github_client_secret = _read_secret_file(
                self.github_client_secret_file, "GitHub client secret"
            )
        if self.openai_api_key_file is not None:
            value = _read_secret_file(self.openai_api_key_file, "OpenAI API key")
            self.openai_api_key = SecretStr(value) if value is not None else None

        if self.environment.casefold() == "production":
            if self.demo_mode:
                raise ValueError("demo mode must be disabled in production")
            if not self.session_cookie_secure:
                raise ValueError("secure session cookies are required in production")
            if self.compile_concurrency != 1:
                raise ValueError("production compile concurrency must be exactly 1")
        if self.ai_provider == "openai" and self.openai_api_key is None:
            raise ValueError("OpenAI provider requires an API key")
        return self


def _read_secret_file(path: Path, label: str) -> str | None:
    try:
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"{label} secret must be a regular non-symlink file")
        if path.stat().st_size > 64 * 1024:
            raise ValueError(f"{label} secret exceeds 64 KiB")
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ValueError(f"cannot read {label} secret") from exc
    return value or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
