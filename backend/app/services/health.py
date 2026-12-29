from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings


async def check_health(db: AsyncSession, settings: Settings) -> tuple[dict, int]:
    db_status = "ok"
    status_code = 200
    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        db_status = "error"
        status_code = 503
    payload = {
        "status": "ok" if status_code == 200 else "degraded",
        "db": db_status,
        "version": settings.version,
    }
    return payload, status_code
