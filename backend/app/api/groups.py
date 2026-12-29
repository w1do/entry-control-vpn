from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.core.db import get_session
from app.services import groups as service

router = APIRouter(prefix="/api/v1/groups", tags=["groups"])


@router.get("")
async def list_groups(
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await service.list_groups(db)


@router.get("/{group_id}")
async def get_group(
    group_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.get_group(db, group_id)


@router.post("", status_code=201)
async def create_group(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.create_group(db, payload, secret_box=request.app.state.secret_box)


@router.patch("/{group_id}")
async def update_group(
    group_id: int,
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.update_group(
        db, group_id, payload, secret_box=request.app.state.secret_box
    )


@router.delete("/{group_id}", status_code=204)
async def delete_group(
    group_id: int,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> Response:
    await service.delete_group(db, group_id, secret_box=request.app.state.secret_box)
    return Response(status_code=204)
