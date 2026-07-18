"""Central least-privilege invocation policy for agent tools."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from types import MappingProxyType

from pydantic import ValidationError

from revenue_manager.application.models import AgentExecutionContext
from revenue_manager.application.ports import AnyToolPort, ToolInputT, ToolOutputT


class ToolInvocationError(RuntimeError):
    """Safe base error that never includes payload or adapter exception details."""

    def __init__(self, tool_name: str, reason: str) -> None:
        self.tool_name = tool_name
        self.reason = reason
        super().__init__(f"Tool '{tool_name}' {reason}.")


class ToolNotFoundError(ToolInvocationError):
    """The requested tool is not registered."""


class ToolAccessDeniedError(ToolInvocationError):
    """The requested tool is not declared for this agent."""


class ToolTimeoutError(ToolInvocationError):
    """The tool exceeded its configured execution budget."""


class ToolContractError(ToolInvocationError):
    """The tool input or output violated its declared Pydantic contract."""


class ToolExecutionError(ToolInvocationError):
    """The implementation failed without leaking its internal exception."""


class ToolConfigurationError(ValueError):
    """The registry and declared agent capabilities are inconsistent."""


class AgentToolExecutor:
    """Filtered tool executor containing only one agent's registered ports."""

    def __init__(
        self,
        *,
        agent_name: str,
        allowed_tools: dict[str, AnyToolPort],
        known_tool_names: frozenset[str],
        timeout_seconds: float,
    ) -> None:
        self._agent_name = agent_name
        self._tools = MappingProxyType(dict(allowed_tools))
        self._known_tool_names = known_tool_names
        self._timeout_seconds = timeout_seconds

    @property
    def available_tools(self) -> frozenset[str]:
        return frozenset(self._tools)

    async def invoke(
        self,
        *,
        name: str,
        payload: ToolInputT,
        output_model: type[ToolOutputT],
        context: AgentExecutionContext,
    ) -> ToolOutputT:
        if name not in self._known_tool_names:
            raise ToolNotFoundError(name, "is not registered")
        if name not in self._tools:
            raise ToolAccessDeniedError(name, f"is not declared for agent '{self._agent_name}'")

        tool = self._tools[name]
        if output_model is not tool.output_model:
            raise ToolContractError(name, "was requested with the wrong output schema")
        try:
            validated_payload = tool.input_model.model_validate(
                payload.model_dump(mode="python"), strict=True
            )
        except ValidationError as exc:
            raise ToolContractError(name, "received invalid input") from exc

        try:
            async with asyncio.timeout(self._timeout_seconds):
                raw_output = await tool.invoke(validated_payload, context)
        except TimeoutError as exc:
            raise ToolTimeoutError(name, "timed out") from exc
        except ToolInvocationError:
            raise
        except Exception as exc:
            raise ToolExecutionError(name, "failed safely") from exc

        if not isinstance(raw_output, tool.output_model):
            raise ToolContractError(name, "returned an invalid output type")
        try:
            validated_output = tool.output_model.model_validate(
                raw_output.model_dump(mode="python"), strict=True
            )
        except ValidationError as exc:
            raise ToolContractError(name, "returned malformed output") from exc
        return validated_output


class ToolRegistry:
    """Immutable registry that creates per-agent least-privilege executors."""

    def __init__(
        self,
        tools: Iterable[AnyToolPort],
        *,
        timeout_seconds: float = 2.0,
    ) -> None:
        if timeout_seconds <= 0:
            raise ToolConfigurationError("tool timeout must be greater than zero")
        registered: dict[str, AnyToolPort] = {}
        for tool in tools:
            if not tool.name or tool.name in registered:
                raise ToolConfigurationError(f"duplicate or empty tool name: {tool.name!r}")
            registered[tool.name] = tool
        self._tools = MappingProxyType(registered)
        self._timeout_seconds = timeout_seconds

    @property
    def names(self) -> frozenset[str]:
        return frozenset(self._tools)

    def for_agent(self, *, agent_name: str, allowed_tools: frozenset[str]) -> AgentToolExecutor:
        missing = allowed_tools - self.names
        if missing:
            joined = ", ".join(sorted(missing))
            raise ToolConfigurationError(
                f"agent '{agent_name}' declares unregistered tools: {joined}"
            )
        subset = {name: self._tools[name] for name in allowed_tools}
        return AgentToolExecutor(
            agent_name=agent_name,
            allowed_tools=subset,
            known_tool_names=self.names,
            timeout_seconds=self._timeout_seconds,
        )


__all__ = [
    "AgentToolExecutor",
    "ToolAccessDeniedError",
    "ToolConfigurationError",
    "ToolContractError",
    "ToolExecutionError",
    "ToolInvocationError",
    "ToolNotFoundError",
    "ToolRegistry",
    "ToolTimeoutError",
]
