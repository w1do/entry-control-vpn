from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, client_ip, get_auth, require_csrf, user_agent
from app.core.db import get_session
from app.services.incidents import ack_incident as ack_incident_service
from app.services.incidents import list_incidents as list_incidents_service
from app.services.incidents import resolve_incident as resolve_incident_service

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])


@router.get("")
async def list_incidents(
    status: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict[str, Any]]:
    items, _ = await list_incidents_service(
        db, status=status, severity=severity, limit=limit
    )
    return items


@router.post("/{incident_id}/ack")
async def ack_incident(
    incident_id: int,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    return await ack_incident_service(
        db,
        incident_id,
        actor=auth.user.email,
        ip=client_ip(request),
        user_agent=user_agent(request),
    )


@router.post("/{incident_id}/resolve")
async def resolve_incident(
    incident_id: int,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    return await resolve_incident_service(
        db,
        incident_id,
        actor=auth.user.email,
        ip=client_ip(request),
        user_agent=user_agent(request),
    )
