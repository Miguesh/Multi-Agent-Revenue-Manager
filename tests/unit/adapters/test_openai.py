"""Network-free tests for the OpenAI structured-output adapter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import pytest
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict

from revenue_manager.adapters.llm.openai import (
    OpenAIStructuredModel,
    StructuredModelEmptyResponseError,
    StructuredModelNotConfiguredError,
    StructuredModelRefusalError,
)


class SampleOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str
    confidence: float


@dataclass(slots=True)
class FakeContent:
    refusal: str | None = None


@dataclass(slots=True)
class FakeOutputItem:
    content: tuple[FakeContent, ...]


@dataclass(slots=True)
class FakeResponse:
    output_parsed: object | None
    id: str = "response-test"
    output: tuple[FakeOutputItem, ...] = ()


class FakeResponses:
    def __init__(
        self,
        response: FakeResponse | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, object]] = []

    async def parse(self, **kwargs: object) -> FakeResponse:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        if self.response is None:
            raise AssertionError("Fake response was not configured")
        return self.response


class FakeOpenAIClient:
    def __init__(self, responses: FakeResponses) -> None:
        self.responses = responses
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def adapter_for(fake: FakeOpenAIClient) -> OpenAIStructuredModel:
    return OpenAIStructuredModel(
        api_key=None,
        model="gpt-test",
        reasoning_effort="medium",
        verbosity="low",
        store=False,
        client=cast(AsyncOpenAI, fake),
    )


@pytest.mark.asyncio
async def test_generate_passes_structured_contract_and_canonical_context() -> None:
    responses = FakeResponses(FakeResponse(output_parsed={"decision": "hold", "confidence": 0.92}))
    fake = FakeOpenAIClient(responses)
    adapter = adapter_for(fake)

    output = await adapter.generate(
        system_prompt="Use validated facts only.",
        user_prompt="Summarize.",
        response_model=SampleOutput,
        context={"z": 2, "a": "first"},
    )

    assert output == SampleOutput(decision="hold", confidence=0.92)
    assert adapter.is_configured
    assert len(responses.calls) == 1
    call = responses.calls[0]
    assert call["model"] == "gpt-test"
    assert call["instructions"] == "Use validated facts only."
    assert call["text_format"] is SampleOutput
    assert call["reasoning"] == {"effort": "medium"}
    assert call["verbosity"] == "low"
    assert call["max_output_tokens"] == 2000
    assert call["store"] is False
    assert call["input"] == 'Summarize.\n\nTrusted context (JSON):\n{"a":"first","z":2}'

    await adapter.close()
    assert fake.closed


@pytest.mark.asyncio
async def test_generate_returns_already_validated_model() -> None:
    expected = SampleOutput(decision="increase", confidence=0.75)
    adapter = adapter_for(FakeOpenAIClient(FakeResponses(FakeResponse(expected))))

    actual = await adapter.generate(
        system_prompt="system",
        user_prompt="user",
        response_model=SampleOutput,
    )

    assert actual is expected


@pytest.mark.asyncio
async def test_missing_credentials_fail_before_network_access() -> None:
    adapter = OpenAIStructuredModel(api_key=None, model="gpt-test")

    assert not adapter.is_configured
    with pytest.raises(StructuredModelNotConfiguredError, match="not configured"):
        await adapter.generate(
            system_prompt="system",
            user_prompt="user",
            response_model=SampleOutput,
        )


@pytest.mark.asyncio
async def test_refusal_is_distinguished_from_empty_output() -> None:
    response = FakeResponse(
        output_parsed=None,
        output=(FakeOutputItem(content=(FakeContent(refusal="Policy refusal"),)),),
    )
    adapter = adapter_for(FakeOpenAIClient(FakeResponses(response)))

    with pytest.raises(StructuredModelRefusalError, match="Policy refusal"):
        await adapter.generate(
            system_prompt="system",
            user_prompt="user",
            response_model=SampleOutput,
        )


@pytest.mark.asyncio
async def test_empty_output_raises_typed_boundary_error() -> None:
    adapter = adapter_for(FakeOpenAIClient(FakeResponses(FakeResponse(None))))

    with pytest.raises(StructuredModelEmptyResponseError, match="SampleOutput"):
        await adapter.generate(
            system_prompt="system",
            user_prompt="user",
            response_model=SampleOutput,
        )


@pytest.mark.asyncio
async def test_provider_failure_is_propagated_without_fallback_data() -> None:
    failure = TimeoutError("provider timeout")
    adapter = adapter_for(FakeOpenAIClient(FakeResponses(error=failure)))

    with pytest.raises(TimeoutError, match="provider timeout"):
        await adapter.generate(
            system_prompt="system",
            user_prompt="user",
            response_model=SampleOutput,
        )
