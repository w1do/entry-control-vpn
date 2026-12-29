from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.api.deps import AuthContext, get_auth
from app.core.db import get_session, get_session_factory
from app.services.jobs import get_job_detail, stream_job_events
from app.services.jobs import list_jobs as list_jobs_service

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


@router.get("")
async def list_jobs(
    server_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    items, _ = await list_jobs_service(db, server_id=server_id, limit=limit)
    return items


@router.get("/{job_id}")
async def get_job(
    job_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await get_job_detail(db, job_id)


@router.get("/{job_id}/stream")
async def stream_job(
    job_id: int,
    request: Request,
    after: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_auth),
) -> EventSourceResponse:
    factory = get_session_factory()
    return EventSourceResponse(
        stream_job_events(factory, job_id, after_seq=after),
        ping=15,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
