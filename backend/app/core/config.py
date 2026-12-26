"""Application configuration loaded from environment variables."""

from decimal import Decimal
from functools import lru_cache
from typing import Literal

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
    tms_circuit_failure_threshold: int = 5
    tms_circuit_cooldown_seconds: float = 30.0
    tms_circuit_max_cooldown_seconds: float = 300.0
    pincode_cache_ttl_days: int = 7

    # LLM Provider settings ("auto" uses Gemini when GEMINI_API_KEY is set, else MockLLMProvider)
    llm_provider: Literal["auto", "mock", "gemini"] = "auto"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.1-flash-lite"
    gemini_fallback_model: str = "gemini-3.1-flash-lite"
    gemini_timeout_seconds: float = 65.0
    llm_usd_to_inr: float = 86.0
    gemini_input_usd_per_1m: float = 0.30
    gemini_output_usd_per_1m: float = 2.50
    gemini_fallback_input_usd_per_1m: float = 0.10
    gemini_fallback_output_usd_per_1m: float = 0.40
    max_conversation_cost_inr: Decimal = Decimal("10.0000")
    max_conversation_turns: int = 20

    # API, Eval Hooks, Tenant Key Vault, Outbox & Reminder Worker settings
    enable_eval_hooks: bool = False
    enable_reminder_worker: bool = False
    enable_outbox_worker: bool = False
    tms_api_key: str | None = None
    key_encryption_secret: str | None = None
    key_vault_ttl_seconds: int = 86400
    reminder_inactivity_minutes: int = 30
    reminder_escalation_minutes: int = 90
    reminder_sweep_interval_seconds: int = 60
    outbox_sweep_interval_seconds: int = 15
    outbox_backoff_base_seconds: float = 15.0
    outbox_backoff_max_seconds: float = 300.0
    outbox_max_attempts: int = 8
    outbox_batch_limit: int = 20
    cors_allow_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
