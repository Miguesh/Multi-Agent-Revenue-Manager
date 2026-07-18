"""OpenAI Responses API implementation of the structured-model port."""

from __future__ import annotations

import json
from collections.abc import Mapping
from time import monotonic
from typing import Any, Literal, TypeVar, cast

from openai import AsyncOpenAI
from openai.types.shared_params.reasoning import Reasoning
from openai.types.shared_params.reasoning_effort import ReasoningEffort
from pydantic import BaseModel

from revenue_manager.application.models import JsonValue
from revenue_manager.application.ports import StructuredModelPort
from revenue_manager.logging import get_logger

ResponseT = TypeVar("ResponseT", bound=BaseModel)

logger = get_logger(__name__)


class StructuredModelError(RuntimeError):
    """Base exception for failures at the model-provider boundary."""


class StructuredModelNotConfiguredError(StructuredModelError):
    """Raised when a live request is attempted without provider credentials."""


class StructuredModelRefusalError(StructuredModelError):
    """Raised when the provider refuses to produce the requested output."""


class StructuredModelEmptyResponseError(StructuredModelError):
    """Raised when the provider returns no parsed structured output."""


class OpenAIStructuredModel(StructuredModelPort):
    """Generate Pydantic outputs with ``AsyncOpenAI.responses.parse``.

    The client is created lazily so that the API can boot for local development,
    migrations, and health diagnostics without making a network call or requiring
    credentials. A client can be injected for deterministic tests.
    """

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        reasoning_effort: ReasoningEffort = "low",
        verbosity: Literal["low", "medium", "high"] = "medium",
        timeout_seconds: float = 90.0,
        max_retries: int = 2,
        max_output_tokens: int = 2_000,
        store: bool = False,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._reasoning_effort = reasoning_effort
        self._verbosity = verbosity
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._max_output_tokens = max_output_tokens
        self._store = store
        self._client = client

    @property
    def is_configured(self) -> bool:
        return self._client is not None or bool(self._api_key)

    def _get_client(self) -> AsyncOpenAI:
        if self._client is None:
            if not self._api_key:
                raise StructuredModelNotConfiguredError(
                    "OpenAI is not configured; set REVENUE_MANAGER_OPENAI_API_KEY"
                )
            self._client = AsyncOpenAI(
                api_key=self._api_key,
                timeout=self._timeout_seconds,
                max_retries=self._max_retries,
            )
        return self._client

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[ResponseT],
        context: Mapping[str, JsonValue] | None = None,
    ) -> ResponseT:
        """Generate and validate one structured response."""

        model_input = user_prompt
        if context:
            serialized_context = json.dumps(
                context,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            model_input = f"{user_prompt}\n\nTrusted context (JSON):\n{serialized_context}"

        started = monotonic()
        reasoning: Reasoning = {"effort": self._reasoning_effort}
        logger.info(
            "structured_model.request_started",
            model=self._model,
            response_schema=response_model.__name__,
        )
        try:
            response = await self._get_client().responses.parse(
                model=self._model,
                instructions=system_prompt,
                input=model_input,
                text_format=response_model,
                reasoning=reasoning,
                verbosity=self._verbosity,
                max_output_tokens=self._max_output_tokens,
                store=self._store,
            )
        except Exception:
            logger.exception(
                "structured_model.request_failed",
                model=self._model,
                response_schema=response_model.__name__,
                duration_ms=round((monotonic() - started) * 1000, 2),
            )
            raise

        parsed = response.output_parsed
        if parsed is None:
            refusal = _find_refusal(response)
            if refusal:
                raise StructuredModelRefusalError(refusal)
            raise StructuredModelEmptyResponseError(
                f"OpenAI returned no {response_model.__name__} output"
            )

        logger.info(
            "structured_model.request_completed",
            model=self._model,
            response_schema=response_model.__name__,
            provider_response_id=getattr(response, "id", None),
            duration_ms=round((monotonic() - started) * 1000, 2),
        )
        if isinstance(parsed, response_model):
            return parsed
        return response_model.model_validate(cast(Any, parsed))

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()


def _find_refusal(response: object) -> str | None:
    """Extract a refusal message without depending on SDK private types."""

    for output_item in getattr(response, "output", ()):
        for content_item in getattr(output_item, "content", ()):
            refusal = getattr(content_item, "refusal", None)
            if isinstance(refusal, str) and refusal:
                return refusal
    return None
