"""Explicit opt-in smoke test for the configured OpenAI Responses model."""

from __future__ import annotations

import os

import pytest
from pydantic import BaseModel, ConfigDict, Field

from revenue_manager.adapters.llm.openai import OpenAIStructuredModel

pytestmark = pytest.mark.live


class LiveSmokeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recommendation: str = Field(min_length=1, max_length=80)
    human_review_required: bool


@pytest.mark.asyncio
async def test_configured_model_returns_schema_validated_output() -> None:
    """Make one real provider call only when a developer supplies a key."""

    api_key = os.getenv("REVENUE_MANAGER_OPENAI_API_KEY", "").strip()
    if not api_key:
        pytest.skip("REVENUE_MANAGER_OPENAI_API_KEY is required for the live smoke test")

    adapter = OpenAIStructuredModel(
        api_key=api_key,
        model=os.getenv("REVENUE_MANAGER_OPENAI_MODEL", "gpt-5.6-sol"),
        reasoning_effort="low",
        verbosity="low",
        timeout_seconds=90,
        max_retries=1,
        store=False,
    )
    try:
        output = await adapter.generate(
            system_prompt="Return only the requested schema. Do not add facts.",
            user_prompt="Recommend holding a price pending human review.",
            response_model=LiveSmokeOutput,
        )
    finally:
        await adapter.close()

    assert output.recommendation
    assert output.human_review_required is True
