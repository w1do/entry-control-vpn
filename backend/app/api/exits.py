from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.core.db import get_session
from app.services import exits as service

router = APIRouter(prefix="/api/v1/exits", tags=["exits"])


@router.get("")
async def list_exits(
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await service.list_exits(db)


@router.post("", status_code=201)
async def create_exit(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.create_exit(db, secret_box=request.app.state.secret_box, payload=payload)


@router.patch("/{exit_id}")
async def update_exit(
    exit_id: int,
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.update_exit(
        db, exit_id, payload, secret_box=request.app.state.secret_box
    )


@router.delete("/{exit_id}", status_code=204)
async def delete_exit(
    exit_id: int,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> Response:
    await service.delete_exit(db, exit_id)
    return Response(status_code=204)


@router.post("/{exit_id}/check")
async def check_exit(
    exit_id: int,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.check_exit(db, exit_id)
