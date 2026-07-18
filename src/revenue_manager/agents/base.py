"""Shared agent plumbing without provider or framework dependencies."""

from __future__ import annotations

from urllib.parse import quote

from pydantic import BaseModel

from revenue_manager.application.models import (
    AgentExecutionContext,
    AgentOutput,
    EvidenceItem,
    JsonValue,
    MemoryRecord,
    OptimizationRequest,
    SourceReference,
)
from revenue_manager.application.ports import (
    AgentToolExecutorPort,
    MemoryPort,
    StructuredModelPort,
)


class BaseAgent[PayloadT: BaseModel, ResultT: AgentOutput]:
    """Inject optional model, memory, and tools into a deterministic agent."""

    name = "base"
    supported_tools: frozenset[str] = frozenset()

    def __init__(
        self,
        *,
        model: StructuredModelPort | None = None,
        memory: MemoryPort | None = None,
        tool_executor: AgentToolExecutorPort | None = None,
    ) -> None:
        self.model = model
        self.memory = memory
        self.tool_executor = tool_executor
        if tool_executor is not None:
            undeclared = tool_executor.available_tools - self.supported_tools
            if undeclared:
                raise ValueError(
                    f"Agent '{self.name}' received undeclared tools: {sorted(undeclared)}"
                )

    async def run(self, payload: PayloadT, context: AgentExecutionContext) -> ResultT:
        raise NotImplementedError

    async def _invoke_tool[ToolResultT: BaseModel](
        self,
        *,
        name: str,
        payload: BaseModel,
        output_model: type[ToolResultT],
        context: AgentExecutionContext,
    ) -> ToolResultT:
        """Invoke one declared tool through the agent's filtered executor."""

        if self.tool_executor is None:
            raise RuntimeError("No tool executor was configured for this agent.")
        return await self.tool_executor.invoke(
            name=name,
            payload=payload,
            output_model=output_model,
            context=context,
        )

    async def _finalize(
        self,
        output: ResultT,
        request: OptimizationRequest,
        context: AgentExecutionContext,
    ) -> ResultT:
        """Best-effort persist a tenant-scoped output snapshot."""

        if self.memory is None:
            return output
        tenant = quote(request.tenant_id, safe="")
        product = quote(request.product.product_id, safe="")
        namespace = f"tenant/{tenant}/product/{product}/agent/{self.name}"
        record = MemoryRecord(
            namespace=namespace,
            key=f"{context.run_id}:{self.name}",
            content=output.model_dump_json(),
            metadata={
                "run_id": str(context.run_id),
                "request_id": str(context.request_id),
                "status": output.status.value,
            },
        )
        try:
            await self.memory.remember(record)
        except Exception:  # memory is non-critical to the current recommendation
            warnings = [
                *output.warnings,
                "Agent memory write failed; current output is unaffected.",
            ]
            return output.model_copy(update={"warnings": warnings})
        return output

    def _evidence(
        self,
        *,
        index: int,
        claim: str,
        value: JsonValue,
        provenance: SourceReference,
    ) -> EvidenceItem:
        return EvidenceItem(
            evidence_id=f"{self.name}:{index}",
            claim=claim,
            value=value,
            provenance=provenance,
        )
