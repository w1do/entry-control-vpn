from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.core.crypto import SecretBox
from app.core.db import get_session
from app.models.ops import Event
from app.models.tunnels import CloudflareSettings
from app.services import cloudflare_tunnels as service

router = APIRouter(prefix="/api/v1/cloudflare-tunnels", tags=["cloudflare-tunnels"])


def _box(request: Request) -> SecretBox:
    return request.app.state.secret_box


def _start_job(request: Request, job_id: int) -> None:
    request.app.state.job_runner.start(job_id)


@router.get("/settings")
async def get_settings(
    request: Request,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    row = await db.get(CloudflareSettings, 1)
    return service.settings_to_dict(row)


@router.put("/settings")
async def put_settings(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    result = await service.save_settings(db, _box(request), payload)
    db.add(
        Event(
            kind="cloudflare_token_saved",
            actor=auth.user.email,
            payload_json={
                "zone_id": result["zone_id"],
                "zone_name": result["zone_name"],
                "api_token_last4": (result["api_token_masked"] or "")[-4:],
            },
        )
    )
    await db.commit()
    return result


@router.post("/settings/check")
async def check_settings(
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.check_settings(db, _box(request))


@router.get("/ports")
async def list_ports(
    request: Request,
    server_id: int = Query(..., ge=1),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.discover_ports(db, _box(request), server_id)


@router.post("/probe")
async def probe_port(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.probe_port(db, _box(request), payload)


@router.get("")
async def list_tunnels(
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await service.list_tunnels(db)


@router.post("", status_code=202)
async def create_tunnel(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    tunnel, job = await service.create_tunnel(db, _box(request), payload)
    _start_job(request, job.id)
    return {
        "tunnel": await service.tunnel_view(db, tunnel),
        "job_id": job.id,
        "status": job.status,
    }


@router.get("/{tunnel_id}")
async def get_tunnel(
    tunnel_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    tunnel = await service.get_tunnel(db, tunnel_id)
    return await service.tunnel_view(db, tunnel)


@router.post("/{tunnel_id}/actions")
async def tunnel_action(
    tunnel_id: int,
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    action = str(payload.get("action") or "")
    tunnel = await service.apply_action(db, _box(request), tunnel_id, action)
    view = await service.tunnel_view(db, tunnel)
    db.add(
        Event(
            kind=f"cloudflare_tunnel_{action}",
            actor=auth.user.email,
            payload_json={"tunnel_id": tunnel.id, "server_id": tunnel.server_id},
        )
    )
    await db.commit()
    return {"tunnel": view}


@router.post("/{tunnel_id}/check")
async def check_tunnel(
    tunnel_id: int,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    tunnel = await service.check_tunnel(db, _box(request), tunnel_id)
    view = await service.tunnel_view(db, tunnel)
    db.add(
        Event(
            kind="cloudflare_tunnel_check",
            actor=auth.user.email,
            payload_json={
                "tunnel_id": tunnel.id,
                "server_id": tunnel.server_id,
                "status": tunnel.status,
            },
        )
    )
    await db.commit()
    return {"tunnel": view}


@router.delete("/{tunnel_id}", status_code=202)
async def delete_tunnel(
    tunnel_id: int,
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    tunnel, job = await service.request_delete(db, tunnel_id, payload)
    db.add(
        Event(
            kind="cloudflare_tunnel_delete_requested",
            actor=auth.user.email,
            payload_json={"tunnel_id": tunnel.id, "server_id": tunnel.server_id},
        )
    )
    await db.commit()
    _start_job(request, job.id)
    return {"tunnel_id": tunnel.id, "job_id": job.id, "status": tunnel.status}


@router.post("/{tunnel_id}/cleanup", status_code=202)
async def retry_cleanup(
    tunnel_id: int,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    tunnel, job = await service.request_cleanup(db, tunnel_id)
    db.add(
        Event(
            kind="cloudflare_tunnel_cleanup_requested",
            actor=auth.user.email,
            payload_json={"tunnel_id": tunnel.id, "server_id": tunnel.server_id},
        )
    )
    await db.commit()
    _start_job(request, job.id)
    return {"tunnel_id": tunnel.id, "job_id": job.id, "status": tunnel.status}


@router.get("/{tunnel_id}/operations")
async def list_operations(
    tunnel_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await service.list_operations(db, tunnel_id, limit=limit)


@router.post("/{tunnel_id}/connector-command")
async def connector_command(
    tunnel_id: int,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Connector token plus ready commands; the only response that carries it."""
    payload = await service.connector_command(db, _box(request), tunnel_id)
    db.add(
        Event(
            kind="cloudflare_tunnel_connector_command",
            actor=auth.user.email,
            payload_json={"tunnel_id": payload["tunnel_id"], "hostname": payload["hostname"]},
        )
    )
    await db.commit()
    return payload


@router.get("/{tunnel_id}/connectors")
async def list_connectors(
    tunnel_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await service.list_connectors(db, tunnel_id)


@router.post("/{tunnel_id}/connectors", status_code=202)
async def add_connector(
    tunnel_id: int,
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    tunnel, job = await service.add_connector(db, tunnel_id, payload)
    db.add(
        Event(
            kind="cloudflare_tunnel_connector_add_requested",
            actor=auth.user.email,
            payload_json={
                "tunnel_id": tunnel.id,
                "server_id": (job.payload_json or {}).get("server_id"),
            },
        )
    )
    await db.commit()
    _start_job(request, job.id)
    return {
        "tunnel_id": tunnel.id,
        "server_id": (job.payload_json or {}).get("server_id"),
        "job_id": job.id,
        "status": job.status,
    }


@router.delete("/{tunnel_id}/connectors/{server_id}", status_code=202)
async def remove_connector(
    tunnel_id: int,
    server_id: int,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    tunnel, job = await service.remove_connector(db, tunnel_id, server_id)
    db.add(
        Event(
            kind="cloudflare_tunnel_connector_remove_requested",
            actor=auth.user.email,
            payload_json={"tunnel_id": tunnel.id, "server_id": server_id},
        )
    )
    await db.commit()
    _start_job(request, job.id)
    return {"tunnel_id": tunnel.id, "server_id": server_id, "job_id": job.id, "status": job.status}
