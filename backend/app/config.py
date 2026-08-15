from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, model_validator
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
    github_client_id: str | None = None
    github_client_secret: str | None = None
    github_callback_url: str = "http://localhost:8000/v1/auth/github/callback"
    web_base_url: str = "http://localhost:3000"
    session_cookie_name: str = "gb_session"
    session_cookie_secure: bool = True
    session_ttl_seconds: int = 60 * 60 * 24 * 7
    oauth_state_ttl_seconds: int = 10 * 60
    ai_provider: Literal["fake", "openai"] = "fake"
    openai_api_key: SecretStr | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-5.6-luna"
    embedding_model: str = "text-embedding-3-small"
    provider_timeout_seconds: float = 60.0

    @model_validator(mode="after")
    def read_database_url_secret(self) -> "Settings":
        if self.database_url_file is not None:
            self.database_url = self.database_url_file.read_text(encoding="utf-8").strip()
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
