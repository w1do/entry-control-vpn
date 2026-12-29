from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mcp import McpKey


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


async def list_mcp_keys(db: AsyncSession) -> list[dict]:
    rows = list((await db.scalars(select(McpKey).order_by(McpKey.id))).all())
    return [
        {
            "id": row.id,
            "name": row.name,
            "scopes": row.scopes or [],
            "created_at": _iso(row.created_at),
            "last_used_at": _iso(row.last_used_at),
            "revoked_at": _iso(row.revoked_at),
        }
        for row in rows
    ]
