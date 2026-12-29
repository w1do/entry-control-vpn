from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError
from app.core.timeutils import utcnow
from app.models.ops import Incident
from app.services.audit import add_event

STATUSES = ("open", "ack", "resolved")
SEVERITIES = ("info", "warning", "critical")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def incident_dict(row: Incident) -> dict[str, Any]:
    return {
        "id": row.id,
        "severity": row.severity,
        "kind": row.kind,
        "subject": row.subject,
        "status": row.status,
        "details": row.details_json or {},
        "created_at": _iso(row.created_at),
        "acked_at": _iso(row.acked_at),
        "resolved_at": _iso(row.resolved_at),
    }


def _validate_filters(status: str | None, severity: str | None) -> None:
    if status is not None and status not in STATUSES:
        raise ApiError("invalid_status", "status: " + ", ".join(STATUSES), 400)
    if severity is not None and severity not in SEVERITIES:
        raise ApiError("invalid_severity", "severity: " + ", ".join(SEVERITIES), 400)


async def list_incidents(
    db: AsyncSession,
    *,
    status: str | None = None,
    severity: str | None = None,
    limit: int = 50,
    before_id: int | None = None,
) -> tuple[list[dict[str, Any]], int | None]:
    _validate_filters(status, severity)
    stmt = select(Incident).order_by(Incident.created_at.desc(), Incident.id.desc())
    if status is not None:
        stmt = stmt.where(Incident.status == status)
    if severity is not None:
        stmt = stmt.where(Incident.severity == severity)
    if before_id is not None:
        stmt = stmt.where(Incident.id < before_id)
    rows = list((await db.scalars(stmt.limit(limit + 1))).all())
    has_more = len(rows) > limit
    page = rows[:limit]
    next_before_id = page[-1].id if has_more and page else None
    return [incident_dict(row) for row in page], next_before_id


async def get_incident(db: AsyncSession, incident_id: int) -> Incident:
    row = await db.get(Incident, incident_id)
    if row is None:
        raise ApiError("incident_not_found", "Инцидент не найден", 404)
    return row


def audit_incident(
    db: AsyncSession,
    *,
    kind: str,
    actor: str,
    incident: Incident,
    ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    add_event(
        db,
        kind,
        actor=actor,
        ip=ip,
        user_agent=user_agent,
        payload={
            "incident_id": incident.id,
            "incident_kind": incident.kind,
            "severity": incident.severity,
            "subject": incident.subject,
        },
    )


async def ack_incident(
    db: AsyncSession,
    incident_id: int,
    *,
    actor: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    incident = await get_incident(db, incident_id)
    if incident.status == "resolved":
        raise ApiError("incident_resolved", "Инцидент уже закрыт", 409)
    if incident.status != "ack":
        incident.status = "ack"
        incident.acked_at = utcnow()
        audit_incident(
            db, kind="incident_ack", actor=actor, incident=incident, ip=ip, user_agent=user_agent
        )
    await db.commit()
    return incident_dict(incident)


async def resolve_incident(
    db: AsyncSession,
    incident_id: int,
    *,
    actor: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    incident = await get_incident(db, incident_id)
    if incident.status != "resolved":
        incident.status = "resolved"
        incident.resolved_at = utcnow()
        audit_incident(
            db,
            kind="incident_resolve",
            actor=actor,
            incident=incident,
            ip=ip,
            user_agent=user_agent,
        )
    await db.commit()
    return incident_dict(incident)
