from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth
from app.core.db import get_session
from app.services.events import list_events as list_events_service

router = APIRouter(prefix="/api/v1/events", tags=["audit"])


@router.get("")
async def list_events(
    limit: int = Query(default=100, ge=1, le=500),
    kind: str | None = Query(default=None),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    items, _ = await list_events_service(db, limit=limit, kind=kind)
    return items
