"""Typed configuration. Every value comes from the environment (prefix ``PULSE_``).

There are no secrets in the repository; ``.env.example`` documents the shape.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PULSE_",
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- runtime -----------------------------------------------------------
    env: Literal["development", "test", "production"] = "development"
    host: str = "127.0.0.1"
    port: int = 8080
    log_level: str = "INFO"
    log_json: bool = True
    version: str = "2.0.0"

    # --- storage -----------------------------------------------------------
    database_url: str = "postgresql://devi@127.0.0.1:55432/pulse_dev"
    db_pool_min: int = 2
    db_pool_max: int = 10
    db_statement_timeout_ms: int = 15_000

    # --- http --------------------------------------------------------------
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    allow_anon_ingest: bool = False
    trusted_proxy_headers: bool = False

    # --- security ----------------------------------------------------------
    jwt_secret: str = "dev-insecure-change-me"
    jwt_issuer: str = "pulse"
    access_ttl_s: int = 900
    refresh_ttl_s: int = 60 * 60 * 24 * 14
    rate_limit_rpm: int = 600
    rate_limit_ingest_rpm: int = 12_000
    require_api_key: bool = True

    # --- ingest ------------------------------------------------------------
    ingest_queue_max: int = 20_000
    ingest_batch_size: int = 250
    ingest_flush_ms: int = 50
    ingest_max_batch_spans: int = 1_000
    ingest_max_body_bytes: int = 5 * 1024 * 1024
    capture_mode_default: Literal["none", "metadata", "full"] = "full"
    pii_policy_default: Literal["off", "redact", "hash"] = "redact"

    # --- providers ---------------------------------------------------------
    groq_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str = ""
    default_provider: Literal["auto", "mock", "groq", "openai", "anthropic"] = "auto"
    default_model: str = "llama-3.1-8b-instant"
    judge_provider: Literal["auto", "mock", "groq", "openai", "anthropic"] = "auto"
    judge_model: str = ""

    # --- alerts ------------------------------------------------------------
    alert_eval_interval_s: int = 30
    webhook_max_retries: int = 3
    webhook_timeout_s: int = 8

    # --- retention ---------------------------------------------------------
    retention_days_default: int = 30
    partition_days_back: int = 14
    partition_days_forward: int = 7

    @field_validator("cors_origins")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def dsn(self) -> str:
        """psycopg-friendly DSN (strip SQLAlchemy-style prefixes if present)."""
        url = self.database_url
        for prefix in ("postgresql+psycopg://", "postgresql+asyncpg://"):
            if url.startswith(prefix):
                url = "postgresql://" + url[len(prefix) :]
        return url

    @property
    def is_prod(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
