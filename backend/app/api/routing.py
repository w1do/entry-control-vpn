from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.core.db import get_session
from app.services import routing as service

router = APIRouter(prefix="/api/v1/routing", tags=["routing"])


@router.get("/profile")
async def get_profile(
    request: Request,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.get_profile(db, secret_box=request.app.state.secret_box)


@router.put("/profile")
async def update_profile(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.update_profile(
        db, payload, secret_box=request.app.state.secret_box
    )


@router.post("/check")
async def check_route(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.check_route(
        db,
        payload,
        secret_box=request.app.state.secret_box,
        artifacts_dir=request.app.state.settings.artifacts_dir,
    )


@router.post("/apply")
async def apply_routing(
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    result = await service.apply_routing(db, secret_box=request.app.state.secret_box)
    request.app.state.job_runner.start(result["job_id"])
    return result


@router.get("/revisions")
async def list_revisions(
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await service.list_revisions(db)


@router.get("/revisions/{revision_id}")
async def get_revision(
    revision_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.get_revision(db, revision_id)
