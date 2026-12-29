from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth
from app.core.db import get_session
from app.services.mcp_keys import list_mcp_keys as list_mcp_keys_service

router = APIRouter(prefix="/api/v1/mcp-keys", tags=["mcp"])


@router.get("")
async def list_mcp_keys(
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await list_mcp_keys_service(db)
