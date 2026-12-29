from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import AuthContext, get_auth
from app.services.tunnels import snapshot

router = APIRouter(prefix="/api/v1/tunnels", tags=["tunnels"])


@router.get("")
async def list_tunnels(
    request: Request,
    auth: AuthContext = Depends(get_auth),
) -> dict:
    return snapshot(request.app.state)
