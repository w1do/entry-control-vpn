from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.core.db import get_session
from app.services.clients import client_connection as client_connection_service
from app.services.clients import client_link as client_link_service
from app.services.clients import client_profile as client_profile_service
from app.services.clients import client_qr as client_qr_service
from app.services.clients import client_stats as client_stats_service
from app.services.clients import create_client as create_client_service
from app.services.clients import delete_client as delete_client_service
from app.services.clients import (
    get_client_view,
    profile_body,
)
from app.services.clients import list_clients as list_clients_service
from app.services.clients import update_client as update_client_service

router = APIRouter(prefix="/api/v1/clients", tags=["clients"])


@router.get("")
async def list_clients(
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await list_clients_service(db)


@router.get("/{client_id}")
async def get_client(
    client_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await get_client_view(db, client_id)


@router.post("", status_code=201)
async def create_client(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await create_client_service(db, payload, request.app.state.secret_box)


@router.patch("/{client_id}")
async def update_client(
    client_id: int,
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await update_client_service(
        db, client_id, payload, request.app.state.secret_box
    )


@router.delete("/{client_id}", status_code=204)
async def delete_client(
    client_id: int,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> Response:
    await delete_client_service(db, client_id, request.app.state.secret_box)
    return Response(status_code=204)


@router.get("/{client_id}/link")
async def client_link(
    client_id: int,
    server_id: int | None = Query(default=None),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await client_link_service(db, client_id, server_id=server_id)


@router.get("/{client_id}/connection")
async def client_connection(
    client_id: int,
    request: Request,
    server_id: int | None = Query(default=None),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await client_connection_service(
        db,
        client_id,
        server_id=server_id,
        public_base_url=request.app.state.settings.public_base_url,
    )


@router.get("/{client_id}/qr.svg")
async def client_qr(
    client_id: int,
    request: Request,
    server_id: int | None = Query(default=None),
    mode: Literal["smart", "vless"] = Query(default="vless"),
    variant: str | None = Query(default=None),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> Response:
    svg = await client_qr_service(
        db,
        client_id,
        server_id=server_id,
        mode=mode,
        variant=variant,
        public_base_url=request.app.state.settings.public_base_url,
    )
    return Response(
        content=svg,
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/{client_id}/profile")
async def client_profile(
    client_id: int,
    mode: Literal["smart", "vless"] = Query(default="smart"),
    server_id: int | None = Query(default=None),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> Response:
    profile = await client_profile_service(db, client_id, mode=mode, server_id=server_id)
    media_type = "text/plain" if profile["mode"] == "vless" else "application/json"
    return Response(
        content=profile_body(profile),
        media_type=media_type,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/{client_id}/stats")
async def client_stats(
    client_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await client_stats_service(db, client_id)
