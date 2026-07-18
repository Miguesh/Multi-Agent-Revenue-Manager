"""Composition-root and executable-entrypoint tests."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
import uvicorn
from pydantic import SecretStr

import revenue_manager.main as main_module
from revenue_manager.agents.executive_summary import ExecutiveSummaryAgent
from revenue_manager.bootstrap import build_container
from revenue_manager.config import Settings


def _sqlite_url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path.as_posix()}"


@pytest.mark.asyncio
async def test_container_lifecycle_wires_deterministic_mode_without_openai(tmp_path: Path) -> None:
    settings = Settings(
        environment="test",
        database_url=_sqlite_url(tmp_path / "container.sqlite3"),
        auto_create_schema=True,
        agent_execution_mode="deterministic",
        log_level="CRITICAL",
    )
    container = build_container(settings)
    executive = cast(ExecutiveSummaryAgent, container.workflow.executive_agent)

    assert not container.model.is_configured
    assert executive.model is None

    await container.start()
    await container.start()
    await container.database.healthcheck()
    assert container._started
    await container.close()
    await container.close()
    assert not container._started


@pytest.mark.asyncio
async def test_container_injects_configured_model_only_in_openai_mode(tmp_path: Path) -> None:
    settings = Settings(
        environment="test",
        database_url=_sqlite_url(tmp_path / "openai-container.sqlite3"),
        auto_create_schema=True,
        openai_api_key=SecretStr("sk-test-only"),
        agent_execution_mode="openai",
        log_level="CRITICAL",
    )
    container = build_container(settings)
    executive = cast(ExecutiveSummaryAgent, container.workflow.executive_agent)

    assert container.model.is_configured
    assert executive.model is container.model

    await container.start()
    await container.close()


def test_run_passes_validated_settings_to_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(environment="test", host="127.0.0.1", port=8123)
    invocation: dict[str, object] = {}

    def fake_run(app_path: str, **kwargs: object) -> None:
        invocation["app_path"] = app_path
        invocation.update(kwargs)

    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(uvicorn, "run", fake_run)

    main_module.run()

    assert invocation == {
        "app_path": "revenue_manager.main:app",
        "host": "127.0.0.1",
        "port": 8123,
        "reload": False,
        "log_config": None,
    }
