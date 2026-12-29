from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.core.db import get_session
from app.services import servers as service
from app.services.servers import AGENT_DELIVERED_ACTIONS

router = APIRouter(prefix="/api/v1/servers", tags=["servers"])


@router.get("")
async def list_servers(
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await service.list_servers(db)


@router.post("/preflight")
async def preflight(
    payload: dict,
    auth: AuthContext = Depends(require_csrf),
) -> dict:
    return await service.preflight_server(
        host=payload.get("host", ""),
        port=payload.get("port", 22),
        user=str(payload.get("user", "root")),
        auth_type=str(payload.get("auth_type", "password")),
        password=payload.get("password"),
        private_key=payload.get("private_key"),
    )


@router.post("", status_code=201)
async def create_server(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    result = await service.create_server(
        db,
        secret_box=request.app.state.secret_box,
        actor=auth.user.email,
        name=payload.get("name", ""),
        host=payload.get("host", ""),
        roles=str(payload.get("roles", "entry")),
        region=payload.get("region"),
        auth_type=str(payload.get("auth_type", "password")),
        password=payload.get("password"),
        private_key=payload.get("private_key"),
        ssh_port=payload.get("port", 22),
        ssh_user=str(payload.get("user", "root")),
        reality_target=payload.get("reality_target"),
    )
    request.app.state.job_runner.start(result["job_id"])
    return result


@router.get("/{server_id}")
async def get_server(
    server_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.get_server_detail(db, server_id)


@router.patch("/{server_id}")
async def update_server(
    server_id: int,
    payload: dict,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.update_server(db, server_id, payload, actor=auth.user.email)


@router.post("/{server_id}/actions", status_code=202)
async def server_action(
    server_id: int,
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    action = str(payload.get("action", ""))
    result = await service.run_server_action(db, server_id, action, actor=auth.user.email)
    if action not in AGENT_DELIVERED_ACTIONS:
        request.app.state.job_runner.start(result["job_id"])
    return result


@router.get("/{server_id}/diagnostics")
async def server_diagnostics(
    server_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.get_server_diagnostics(db, server_id)


@router.delete("/{server_id}", status_code=202)
async def delete_server(
    server_id: int,
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    result = await service.delete_server(
        db,
        server_id,
        actor=auth.user.email,
        confirm_name=str(payload.get("confirm_name", "")),
        force=bool(payload.get("force", False)),
    )
    if "job_id" in result:
        request.app.state.job_runner.start(result["job_id"])
    return result
