"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the Dellivery NDR Rescue service."""

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+asyncpg://dellivery:dellivery@localhost:5433/dellivery_ndr"
    app_env: str = "development"
    log_level: str = "INFO"
    sql_echo: bool = False

    # Dellivery TMS integration settings
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_rpm_budget: int = 24
    tms_connect_timeout_seconds: float = 5.0
    tms_read_timeout_seconds: float = 15.0
    tms_max_read_attempts: int = 3
    tms_max_mutation_attempts: int = 4
    tms_backoff_base_seconds: float = 0.5
    tms_backoff_max_seconds: float = 8.0
    pincode_cache_ttl_days: int = 7


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
