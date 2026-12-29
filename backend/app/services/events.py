from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ops import Event


def event_dict(row: Event) -> dict:
    return {
        "id": row.id,
        "ts": row.ts.isoformat() if row.ts else None,
        "kind": row.kind,
        "actor": row.actor,
        "ip": row.ip,
        "user_agent": row.user_agent,
        "payload": row.payload_json,
    }


async def list_events(
    db: AsyncSession,
    *,
    limit: int = 100,
    kind: str | None = None,
    before_id: int | None = None,
) -> tuple[list[dict], int | None]:
    stmt = select(Event).order_by(Event.id.desc())
    if kind:
        stmt = stmt.where(Event.kind == kind)
    if before_id is not None:
        stmt = stmt.where(Event.id < before_id)
    rows = list((await db.scalars(stmt.limit(limit + 1))).all())
    has_more = len(rows) > limit
    page = rows[:limit]
    next_before_id = page[-1].id if has_more and page else None
    return [event_dict(row) for row in page], next_before_id
