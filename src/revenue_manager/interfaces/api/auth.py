"""Tenant-scoped API-key authentication for the REST boundary."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Annotated

from fastapi import Header, Request

from revenue_manager.config import Settings
from revenue_manager.interfaces.api.errors import ApiProblemError


@dataclass(frozen=True, slots=True)
class Principal:
    """Authenticated tenant identity resolved at the HTTP edge."""

    tenant_id: str | None
    authenticated: bool
    subject: str


async def authenticate_tenant(
    request: Request,
    tenant_id: Annotated[
        str | None, Header(alias="X-Tenant-ID", min_length=1, max_length=255)
    ] = None,
    api_key: Annotated[str | None, Header(alias="X-API-Key", min_length=1, max_length=4096)] = None,
) -> Principal:
    """Authenticate a tenant without leaking whether an identifier exists."""

    settings: Settings = request.app.state.container.settings
    normalized_tenant = tenant_id.strip() if tenant_id else None
    if not settings.auth_enabled:
        return Principal(
            tenant_id=normalized_tenant,
            authenticated=False,
            subject=f"development:{normalized_tenant or 'anonymous'}",
        )

    expected = settings.tenant_api_key(normalized_tenant or "")
    supplied = api_key or ""
    if not normalized_tenant or expected is None or not secrets.compare_digest(expected, supplied):
        raise ApiProblemError(
            status=401,
            title="Authentication required",
            detail="Valid tenant credentials are required.",
            problem_type="urn:revenue-manager:problem:authentication-required",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    return Principal(
        tenant_id=normalized_tenant,
        authenticated=True,
        subject=f"tenant-api-key:{normalized_tenant}",
    )


def authorize_tenant(principal: Principal, tenant_id: str) -> None:
    """Require an authenticated/header tenant to match submitted data."""

    if principal.tenant_id is not None and principal.tenant_id != tenant_id:
        raise ApiProblemError(
            status=403,
            title="Tenant mismatch",
            detail="The authenticated tenant cannot submit data for another tenant.",
            problem_type="urn:revenue-manager:problem:tenant-mismatch",
        )


def can_access_tenant(principal: Principal, tenant_id: str) -> bool:
    """Return whether a principal may access an existing tenant resource."""

    return principal.tenant_id is None or secrets.compare_digest(principal.tenant_id, tenant_id)


__all__ = ["Principal", "authenticate_tenant", "authorize_tenant", "can_access_tenant"]
