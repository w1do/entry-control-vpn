from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.timeutils import utcnow
from app.models.auth import AuthSession, User
from app.models.tunnels import CloudflareSettings
from app.services.backup import MIN_PASSPHRASE_LEN
from app.services.cloudflare_tunnels import settings_to_dict


async def settings_overview(db: AsyncSession, settings: Settings) -> dict:
    now = utcnow()
    cloudflare_row = await db.get(CloudflareSettings, 1)
    active_sessions = int(
        await db.scalar(
            select(func.count(AuthSession.id)).where(
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            )
        )
        or 0
    )
    users = int(await db.scalar(select(func.count(User.id))) or 0)
    return {
        "panel": settings.public_dict(),
        "versions": {
            "panel": settings.version,
            "xray": settings.xray_version,
            "agent": settings.agent_version,
        },
        "backup": {
            "configured": bool(settings.backup_passphrase),
            "min_length": MIN_PASSPHRASE_LEN,
        },
        "cloudflare": settings_to_dict(cloudflare_row),
        "security": {
            "users": users,
            "active_sessions": active_sessions,
        },
        "generated_at": now.isoformat(),
    }
