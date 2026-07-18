"""HTTP-specific request and response contracts."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from revenue_manager.application.models import RunStatus


class RunSubmission(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: str = "1.0"
    run_id: str
    status: RunStatus
    created: bool
    links: dict[str, str]


class ApprovalRequest(BaseModel):
    """Optional note attached to an approval by the authenticated principal."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    note: str | None = Field(default=None, max_length=2000)


class AgentDescriptor(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    responsibility: str
    memory_scope: str
    tools: list[str]
    output_schema: str


class AgentCatalog(BaseModel):
    schema_version: str = "1.0"
    agents: list[AgentDescriptor]


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str
    timestamp: datetime


class ReadinessResponse(HealthResponse):
    checks: dict[str, str]


class ProblemDetail(BaseModel):
    """Documentation schema for RFC 9457-compatible problem responses."""

    type: str
    title: str
    status: int
    detail: str
    instance: str
    request_id: str | None = None
