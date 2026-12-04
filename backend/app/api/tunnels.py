from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import AuthContext, get_auth

router = APIRouter(prefix="/api/v1/tunnels", tags=["tunnels"])


@router.get("")
async def list_tunnels(
    request: Request,
    auth: AuthContext = Depends(get_auth),
) -> dict:
    """State of the panel-managed reverse SSH tunnels per server."""
    manager = getattr(request.app.state, "tunnel_manager", None)
    if manager is None:
        return {"enabled": False, "remote_port": None, "dest_port": None, "servers": []}
    return manager.snapshot()
