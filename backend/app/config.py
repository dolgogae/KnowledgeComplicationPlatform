from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="KCP_",
        extra="ignore",
    )

    environment: str = "development"
    database_url: str = "postgresql+asyncpg://group_brain:group_brain@localhost:5432/group_brain"
    log_level: str = "INFO"
    demo_mode: bool = False
    object_store_path: str = "/var/lib/group-brain/objects"


@lru_cache
def get_settings() -> Settings:
    return Settings()
