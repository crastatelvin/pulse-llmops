"""Typed configuration. Every value comes from the environment (prefix ``PULSE_``).

There are no secrets in the repository; ``.env.example`` documents the shape.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import field_validator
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
    database_read_url: str = ""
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
    # Credentials (leave empty; a provider is only offered when its key exists).
    groq_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    google_api_key: str = ""
    mistral_api_key: str = ""
    together_api_key: str = ""
    openrouter_api_key: str = ""
    deepseek_api_key: str = ""
    xai_api_key: str = ""
    cerebras_api_key: str = ""
    fireworks_api_key: str = ""
    azure_api_key: str = ""
    custom_api_key: str = ""

    # Base URLs (override for proxies, gateways or self-hosted runtimes).
    openai_base_url: str = "https://api.openai.com/v1"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    anthropic_base_url: str = "https://api.anthropic.com/v1"
    google_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    mistral_base_url: str = "https://api.mistral.ai/v1"
    together_base_url: str = "https://api.together.xyz/v1"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    xai_base_url: str = "https://api.x.ai/v1"
    cerebras_base_url: str = "https://api.cerebras.ai/v1"
    fireworks_base_url: str = "https://api.fireworks.ai/inference/v1"
    azure_base_url: str = ""          # https://<resource>.openai.azure.com
    azure_deployment: str = ""
    azure_api_version: str = "2024-10-21"
    ollama_base_url: str = "http://127.0.0.1:11434"
    lmstudio_base_url: str = "http://127.0.0.1:1234/v1"
    vllm_base_url: str = "http://127.0.0.1:8000/v1"
    llamacpp_base_url: str = "http://127.0.0.1:8081/v1"
    custom_base_url: str = ""

    # Embeddings (semantic search over span payloads)
    embedding_provider: str = "auto"
    embedding_model: str = ""
    embedding_dim: int = 768
    embedding_backfill_enabled: bool = True
    embedding_backfill_batch: int = 50

    # Selection
    default_provider: str = "auto"
    default_model: str = "llama-3.1-8b-instant"
    judge_provider: str = "auto"
    judge_model: str = ""

    # --- alerts ------------------------------------------------------------
    alert_eval_interval_s: int = 30
    webhook_max_retries: int = 3
    webhook_timeout_s: int = 8

    # --- retention ---------------------------------------------------------
    retention_days_default: int = 30
    # Dashboards read pre-aggregated minutes for ranges longer than this.
    rollup_threshold_hours: int = 24
    rollup_refresh_minutes: int = 180
    export_dir: str = "./exports"
    export_enabled: bool = True
    drop_after_export: bool = True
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
