from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.db import get_session_factory
from app.services.health import check_health

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz(request: Request) -> JSONResponse:
    settings = request.app.state.settings
    async with get_session_factory()() as session:
        payload, status_code = await check_health(session, settings)
    return JSONResponse(payload, status_code=status_code)
