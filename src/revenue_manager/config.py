"""Environment-backed service configuration.

The settings object is deliberately infrastructure-only: domain and application
code receive explicit values through their constructors and never read process
environment variables directly.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "staging", "production"]
LogFormat = Literal["json", "console"]
ReasoningEffort = Literal["none", "low", "medium", "high", "xhigh", "max"]
AgentExecutionMode = Literal["deterministic", "openai"]

_MIN_DEPLOYED_API_KEY_LENGTH = 16


class Settings(BaseSettings):
    """Validated runtime settings loaded from environment variables and ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="REVENUE_MANAGER_",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Multi-Agent Revenue Manager"
    app_version: str = "0.1.0"
    environment: Environment = "development"
    api_prefix: str = "/v1"
    docs_enabled: bool = True

    host: str = "0.0.0.0"  # noqa: S104 - intended container bind address
    port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: list[str] = Field(default_factory=list)
    trusted_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "testserver"]
    )

    auth_enabled: bool = False
    auth_api_keys: dict[str, SecretStr] = Field(default_factory=dict)

    database_url: str = Field(
        default="sqlite+aiosqlite:///./revenue_manager.db",
        repr=False,
    )
    database_echo: bool = False
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_max_overflow: int = Field(default=20, ge=0, le=200)
    auto_create_schema: bool = True

    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-5.6-sol"
    openai_reasoning_effort: ReasoningEffort = "low"
    openai_verbosity: Literal["low", "medium", "high"] = "medium"
    openai_timeout_seconds: float = Field(default=90.0, gt=0, le=600)
    openai_max_retries: int = Field(default=2, ge=0, le=10)
    openai_max_output_tokens: int = Field(default=2_000, ge=128, le=100_000)
    openai_store: bool = False
    agent_execution_mode: AgentExecutionMode = "deterministic"

    log_level: str = "INFO"
    log_format: LogFormat = "json"

    max_concurrent_runs: int = Field(default=4, ge=1, le=100)
    max_queued_runs: int = Field(default=100, ge=0, le=10_000)
    shutdown_grace_seconds: float = Field(default=30.0, ge=0, le=300)
    idempotency_key_max_length: int = Field(default=255, ge=16, le=1024)
    metrics_enabled: bool = True

    @model_validator(mode="after")
    def validate_production_safety(self) -> Self:
        """Reject development conveniences in production."""

        for tenant_id, secret in self.auth_api_keys.items():
            secret_value = secret.get_secret_value()
            if not tenant_id or tenant_id != tenant_id.strip():
                raise ValueError("tenant API key identifiers must be non-blank and unpadded")
            if not secret_value or secret_value != secret_value.strip():
                raise ValueError("tenant API key secrets must be non-blank and unpadded")
            if (
                self.environment in {"staging", "production"}
                and len(secret_value) < _MIN_DEPLOYED_API_KEY_LENGTH
            ):
                raise ValueError(
                    f"deployed tenant API keys must contain at least "
                    f"{_MIN_DEPLOYED_API_KEY_LENGTH} characters"
                )

        if self.environment == "production":
            if self.database_url.startswith("sqlite"):
                raise ValueError("production requires a non-SQLite database")
            if self.auto_create_schema:
                raise ValueError("production requires migrations; disable auto_create_schema")
        if self.environment in {"staging", "production"} and not self.auth_enabled:
            raise ValueError("staging and production require auth_enabled=true")
        if self.agent_execution_mode == "openai":
            openai_key = (
                self.openai_api_key.get_secret_value() if self.openai_api_key is not None else ""
            )
            if not openai_key.strip():
                raise ValueError("OpenAI execution requires REVENUE_MANAGER_OPENAI_API_KEY")
        if self.environment == "production":
            if not self.auth_api_keys:
                raise ValueError("production requires at least one tenant API key")
            if self.docs_enabled:
                raise ValueError("production requires docs_enabled=false")
            if self.metrics_enabled:
                raise ValueError("production requires metrics_enabled=false at the public API")
        if self.auth_enabled and not self.auth_api_keys:
            raise ValueError("auth_enabled requires at least one tenant API key")
        if not self.trusted_hosts:
            raise ValueError("trusted_hosts must contain at least one host")
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def openai_api_key_value(self) -> str | None:
        return self.openai_api_key.get_secret_value() if self.openai_api_key else None

    def tenant_api_key(self, tenant_id: str) -> str | None:
        """Return a tenant credential without serializing it into logs."""

        value = self.auth_api_keys.get(tenant_id)
        return value.get_secret_value() if value is not None else None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return one immutable-by-convention settings instance per process."""

    return Settings()
