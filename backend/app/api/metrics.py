from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth
from app.api.errors import ApiError
from app.core.db import get_session
from app.core.timeutils import utcnow
from app.models.ops import Incident, MetricsBucket
from app.models.servers import Server
from app.services.metrics import client_metrics as build_client_metrics
from app.services.metrics import node_metrics as build_node_metrics
from app.services.metrics import overview as build_overview
from app.services.metrics import traffic as build_traffic
from app.services.metrics_agg import service_uptime_seconds

router = APIRouter(prefix="/api/v1/metrics", tags=["metrics"])
prometheus_router = APIRouter(tags=["prometheus"])


@router.get("/overview")
async def overview(
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await build_overview(db)


@router.get("/traffic")
async def traffic(
    range_name: str = Query(default="24h", alias="range"),
    group_by: str = Query(default="server"),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await build_traffic(db, range_name, group_by)


@router.get("/node/{server_id}")
async def node_metrics(
    server_id: int,
    range_name: str = Query(default="24h", alias="range"),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await build_node_metrics(db, server_id, range_name)


@router.get("/client/{client_id}")
async def client_metrics(
    client_id: int,
    range_name: str = Query(default="24h", alias="range"),
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    return await build_client_metrics(db, client_id, range_name)


@prometheus_router.get("/metrics")
async def prometheus_metrics(
    request: Request,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_session),
) -> Response:
    settings = request.app.state.settings
    if not settings.metrics_token:
        raise ApiError("metrics_disabled", "METRICS_TOKEN не задан", 404)
    expected = f"Bearer {settings.metrics_token}"
    if authorization != expected:
        raise ApiError("unauthorized", "Неверный METRICS_TOKEN", 401)
    now = utcnow()
    servers = list((await db.scalars(select(Server))).all())
    lines: list[str] = []
    lines.append("# HELP vpn_node_up Node online status")
    lines.append("# TYPE vpn_node_up gauge")
    for server in servers:
        up = 1 if server.status == "online" else 0
        lines.append(f'vpn_node_up{{server="{server.name}"}} {up}')
    lines.append("# HELP vpn_xray_up Xray process status reported by heartbeat")
    lines.append("# TYPE vpn_xray_up gauge")
    for server in servers:
        up = 1 if server.status in {"online", "degraded"} else 0
        lines.append(f'vpn_xray_up{{server="{server.name}"}} {up}')
    totals = await db.execute(
        select(
            MetricsBucket.server_id,
            func.sum(MetricsBucket.up_bytes + MetricsBucket.down_bytes),
            func.sum(MetricsBucket.conns),
        )
        .where(MetricsBucket.bucket_ts >= now - timedelta(hours=24), MetricsBucket.client_id.is_(None))
        .group_by(MetricsBucket.server_id)
    )
    lines.append("# HELP vpn_traffic_bytes_total Traffic in the last 24h")
    lines.append("# TYPE vpn_traffic_bytes_total counter")
    lines.append("# HELP vpn_connections_active Accepted connections in the last 15s bucket")
    lines.append("# TYPE vpn_connections_active gauge")
    names = {server.id: server.name for server in servers}
    for server_id, total, conns in totals.all():
        name = names.get(int(server_id or 0), str(server_id))
        lines.append(f'vpn_traffic_bytes_total{{server="{name}"}} {int(total or 0)}')
        lines.append(f'vpn_connections_active{{server="{name}"}} {int(conns or 0)}')
    open_incidents = int(
        await db.scalar(select(func.count(Incident.id)).where(Incident.status == "open")) or 0
    )
    lines.append("# HELP vpn_incidents_open Open incidents")
    lines.append("# TYPE vpn_incidents_open gauge")
    lines.append(f"vpn_incidents_open {open_incidents}")
    lines.append("# HELP vpn_uptime_seconds Panel process uptime in seconds")
    lines.append("# TYPE vpn_uptime_seconds gauge")
    lines.append(f"vpn_uptime_seconds {service_uptime_seconds(now)}")
    return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")
