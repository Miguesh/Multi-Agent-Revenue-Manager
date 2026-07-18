"""Configuration safety and logging-boundary tests."""

from __future__ import annotations

import logging

import pytest
import structlog
from pydantic import SecretStr, ValidationError

from revenue_manager.config import Settings
from revenue_manager.logging import (
    bind_correlation_context,
    clear_correlation_context,
    configure_logging,
    correlation_context,
    get_logger,
    redact_secrets,
)


def test_production_rejects_development_database() -> None:
    with pytest.raises(ValidationError, match="non-SQLite database"):
        Settings(environment="production")


def test_production_requires_migrations() -> None:
    with pytest.raises(ValidationError, match="disable auto_create_schema"):
        Settings(
            environment="production",
            database_url="postgresql+asyncpg://service:secret@database/revenue",
        )


def test_production_requires_authentication() -> None:
    with pytest.raises(ValidationError, match="auth_enabled=true"):
        Settings(
            environment="production",
            database_url="postgresql+asyncpg://service:secret@database/revenue",
            auto_create_schema=False,
        )


def test_openai_mode_requires_key_in_production() -> None:
    with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
        Settings(
            environment="production",
            database_url="postgresql+asyncpg://service:secret@database/revenue",
            auto_create_schema=False,
            auth_enabled=True,
            auth_api_keys={"tenant-a": SecretStr("tenant-secret-value")},
            agent_execution_mode="openai",
        )


def test_valid_deterministic_production_settings_do_not_require_openai() -> None:
    settings = Settings(
        environment="production",
        database_url="postgresql+asyncpg://service:secret@database/revenue",
        auto_create_schema=False,
        auth_enabled=True,
        auth_api_keys={"tenant-a": SecretStr("tenant-secret-value")},
        agent_execution_mode="deterministic",
        trusted_hosts=["revenue.example.com"],
        docs_enabled=False,
        metrics_enabled=False,
    )

    assert settings.is_production
    assert settings.openai_api_key_value is None
    assert settings.tenant_api_key("tenant-a") == "tenant-secret-value"
    assert settings.tenant_api_key("unknown") is None
    assert "tenant-secret-value" not in repr(settings)
    assert "service:secret" not in repr(settings)


def test_production_disables_interactive_api_docs() -> None:
    with pytest.raises(ValidationError, match="docs_enabled=false"):
        Settings(
            environment="production",
            database_url="postgresql+asyncpg://service:secret@database/revenue",
            auto_create_schema=False,
            auth_enabled=True,
            auth_api_keys={"tenant-a": SecretStr("tenant-secret-value")},
            docs_enabled=True,
        )


def test_deployed_environments_fail_closed_for_auth_and_public_metrics() -> None:
    with pytest.raises(ValidationError, match="auth_enabled=true"):
        Settings(environment="staging")
    with pytest.raises(ValidationError, match="metrics_enabled=false"):
        Settings(
            environment="production",
            database_url="postgresql+asyncpg://service:secret@database/revenue",
            auto_create_schema=False,
            auth_enabled=True,
            auth_api_keys={"tenant-a": SecretStr("tenant-secret-value")},
            docs_enabled=False,
            metrics_enabled=True,
        )


def test_openai_mode_requires_a_key_in_every_environment() -> None:
    with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
        Settings(environment="test", agent_execution_mode="openai")


def test_auth_and_trusted_hosts_are_validated_in_all_environments() -> None:
    with pytest.raises(ValidationError, match="at least one tenant API key"):
        Settings(environment="test", auth_enabled=True)
    with pytest.raises(ValidationError, match="trusted_hosts"):
        Settings(environment="test", trusted_hosts=[])


@pytest.mark.parametrize(
    "auth_api_keys",
    [
        {"": SecretStr("otherwise-valid-secret")},
        {" tenant-a": SecretStr("otherwise-valid-secret")},
        {"tenant-a": SecretStr("")},
        {"tenant-a": SecretStr("   ")},
        {"tenant-a": SecretStr(" padded-secret ")},
    ],
)
def test_tenant_credentials_reject_blank_or_padded_values(
    auth_api_keys: dict[str, SecretStr],
) -> None:
    with pytest.raises(ValidationError, match="non-blank and unpadded"):
        Settings(environment="test", auth_enabled=True, auth_api_keys=auth_api_keys)


def test_deployed_tenant_credentials_require_minimum_entropy_budget() -> None:
    with pytest.raises(ValidationError, match="at least 16 characters"):
        Settings(
            environment="staging",
            auth_enabled=True,
            auth_api_keys={"tenant-a": SecretStr("too-short")},
        )


def test_openai_mode_rejects_a_blank_secret_object() -> None:
    with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
        Settings(
            environment="test",
            agent_execution_mode="openai",
            openai_api_key=SecretStr("   "),
        )


def test_secret_redaction_is_recursive_and_handles_free_text() -> None:
    event = {
        "authorization": "Bearer top-secret-token",
        "nested": {
            "api-key": "sk-live-secret",
            "message": "password=hunter2 token:abc123 safe=value",
        },
        "items": [{"credential": "private", "name": "visible"}],
    }

    redacted = redact_secrets(logging.getLogger(__name__), "info", event)

    rendered = repr(redacted)
    assert "top-secret-token" not in rendered
    assert "sk-live-secret" not in rendered
    assert "hunter2" not in rendered
    assert "abc123" not in rendered
    assert "private" not in rendered
    assert "visible" in rendered
    assert "[REDACTED]" in rendered


def test_logging_configuration_redacts_output(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(Settings(environment="test", log_format="json", log_level="INFO"))

    get_logger("redaction-test").info(
        "safe.event",
        api_key="sk-do-not-log",
        detail="Authorization: Bearer bearer-do-not-log",
        product_id="sku-visible",
    )

    output = capsys.readouterr().err
    assert "sk-do-not-log" not in output
    assert "bearer-do-not-log" not in output
    assert "sku-visible" in output
    assert "[REDACTED]" in output


def test_logging_redacts_secrets_inside_formatted_exceptions(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging(Settings(environment="test", log_format="json", log_level="INFO"))

    try:
        raise RuntimeError("Authorization: Bearer synthetic-audit-token")
    except RuntimeError:
        get_logger("redaction-test").exception("provider.failed")

    output = capsys.readouterr().err
    assert "synthetic-audit-token" not in output
    assert "[REDACTED]" in output


def test_correlation_context_is_scoped_and_restored() -> None:
    clear_correlation_context()
    bind_correlation_context(request_id="request-outer")

    with correlation_context(request_id="request-inner", run_id="run-1"):
        current = structlog.contextvars.get_contextvars()
        assert current == {"request_id": "request-inner", "run_id": "run-1"}

    assert structlog.contextvars.get_contextvars() == {"request_id": "request-outer"}
    clear_correlation_context()
