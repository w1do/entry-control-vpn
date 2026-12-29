from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.core.db import get_session
from app.services import sites as service
from app.services.presets import preset_list

router = APIRouter(prefix="/api/v1/sites", tags=["sites"])


@router.get("/presets")
async def site_presets(auth: AuthContext = Depends(get_auth)) -> list[dict]:
    return preset_list()


@router.get("")
async def list_sites(
    group_id: int | None = Query(default=None),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await service.list_sites(db, group_id=group_id)


@router.post("", status_code=201)
async def create_site(
    payload: dict,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.create_site(db, payload)


@router.patch("/{rule_id}")
async def update_site(
    rule_id: int,
    payload: dict,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.update_site(db, rule_id, payload)


@router.delete("/{rule_id}", status_code=204)
async def delete_site(
    rule_id: int,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> Response:
    await service.delete_site(db, rule_id)
    return Response(status_code=204)
