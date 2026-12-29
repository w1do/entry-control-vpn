from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.errors import ApiError
from app.compiler.transports import MAIN_VARIANT, VARIANTS, variant_by_id
from app.core.security import new_uuid
from app.core.timeutils import utcnow
from app.models.ops import Event, MetricsBucket
from app.models.servers import Server, ServerSecret
from app.services.entry_health import health_map, pick_variant
from app.services.jobs import create_job
from app.services.reality import generate_x25519, new_short_id
from app.services.ssh import SSHConnectionError
from app.services.ssh import preflight as ssh_preflight

ROLES = {"entry", "exit", "both"}
ACTIONS = {"reapply", "restart", "reinstall", "diagnose"}
DESTRUCTIVE_ACTIONS = {"reinstall"}
AGENT_DELIVERED_ACTIONS = {"reapply", "restart", "diagnose"}
REALITY_DESTS = [
    "example.com",
    "www.microsoft.com",
    "www.apple.com",
    "www.cloudflare.com",
    "www.amazon.com",
]
ACTION_JOB_TYPES = {
    "reapply": "reapply",
    "restart": "restart_services",
    "reinstall": "reinstall",
    "diagnose": "diagnose",
}
_REALITY_TARGET_RE = re.compile(r"[a-z0-9.-]{1,253}")


def entry_ports(server: Server) -> list[dict[str, Any]]:
    if getattr(server, "roles", None) not in {"entry", "both"}:
        return []
    measured = health_map(server)
    recommended = pick_variant(server, health=measured).id
    preferred = server.preferred_variant or MAIN_VARIANT.id
    return [
        {
            "id": variant.id,
            "label": variant.label,
            "network": variant.network,
            "port": variant.port,
            "healthy": measured.get(variant.id, {}).get("ok"),
            "delay_ms": measured.get(variant.id, {}).get("delay_ms"),
            "checked_at": measured.get(variant.id, {}).get("checked_at"),
            "preferred": variant.id == preferred,
            "recommended": variant.id == recommended,
        }
        for variant in VARIANTS
    ]


def server_dict(
    server: Server, traffic_24h: int = 0, uptime_24h_pct: int | None = None
) -> dict[str, Any]:
    secret = server.secret
    return {
        "id": server.id,
        "name": server.name,
        "host": server.host,
        "ssh_port": server.ssh_port,
        "ssh_user": server.ssh_user,
        "auth_type": server.auth_type,
        "roles": server.roles,
        "region": server.region,
        "status": server.status,
        "agent_version": server.agent_version,
        "xray_version": server.xray_version,
        "last_seen_at": server.last_seen_at.isoformat() if server.last_seen_at else None,
        "created_at": server.created_at.isoformat() if server.created_at else None,
        "host_fingerprint": server.host_fingerprint,
        "revision_id": server.revision_id,
        "degraded_reason": server.degraded_reason,
        "base_dir": server.base_dir,
        "traffic_24h": traffic_24h,
        "uptime_24h_pct": uptime_24h_pct,
        "preferred_variant": server.preferred_variant or MAIN_VARIANT.id,
        "effective_variant": pick_variant(server).id,
        "entry_ports": entry_ports(server),
        "reality": None
        if secret is None
        else {
            "public_key": secret.reality_public_key,
            "dest": secret.real_dest,
            "sni": secret.real_sni,
            "short_ids": secret.short_ids_json,
        },
    }


async def traffic_map(db: AsyncSession, server_ids: list[int]) -> dict[int, int]:
    if not server_ids:
        return {}
    rows = await db.execute(
        select(MetricsBucket.server_id, func.sum(MetricsBucket.up_bytes + MetricsBucket.down_bytes))
        .where(
            MetricsBucket.server_id.in_(server_ids),
            MetricsBucket.client_id.is_(None),
            MetricsBucket.bucket_ts >= utcnow() - timedelta(hours=24),
        )
        .group_by(MetricsBucket.server_id)
    )
    return {int(server_id): int(total or 0) for server_id, total in rows.all()}


async def uptime_map(db: AsyncSession, server_ids: list[int]) -> dict[int, int]:
    if not server_ids:
        return {}
    rows = await db.execute(
        select(MetricsBucket.server_id, func.count(func.distinct(MetricsBucket.bucket_ts)))
        .where(
            MetricsBucket.server_id.in_(server_ids),
            MetricsBucket.client_id.is_(None),
            MetricsBucket.resolution == "15s",
            MetricsBucket.bucket_ts >= utcnow() - timedelta(hours=24),
        )
        .group_by(MetricsBucket.server_id)
    )
    expected = max(1, (24 * 3600) // 15)
    return {
        int(server_id): min(100, round(int(count or 0) / expected * 100))
        for server_id, count in rows.all()
    }


async def list_servers(
    db: AsyncSession,
    *,
    roles: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    stmt = select(Server).options(selectinload(Server.secret)).order_by(Server.id)
    if roles:
        stmt = stmt.where(Server.roles == roles)
    if status:
        stmt = stmt.where(Server.status == status)
    servers = list((await db.scalars(stmt)).all())
    traffic = await traffic_map(db, [server.id for server in servers])
    uptime = await uptime_map(db, [server.id for server in servers])
    return [
        server_dict(server, traffic.get(server.id, 0), uptime.get(server.id))
        for server in servers
    ]


async def server_or_404(db: AsyncSession, server_id: int) -> Server:
    server = await db.scalar(
        select(Server).options(selectinload(Server.secret)).where(Server.id == server_id)
    )
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    return server


async def get_server_detail(db: AsyncSession, server_id: int) -> dict[str, Any]:
    server = await server_or_404(db, server_id)
    traffic = await traffic_map(db, [server.id])
    uptime = await uptime_map(db, [server.id])
    payload = server_dict(server, traffic.get(server.id, 0), uptime.get(server.id))
    payload["actions"] = sorted(ACTIONS)
    return payload


async def preflight_server(
    *,
    host: Any,
    port: Any,
    user: str,
    auth_type: str,
    password: str | None,
    private_key: str | None,
) -> dict:
    clean_host = str(host or "").strip()
    if not clean_host:
        raise ApiError("invalid_host", "Укажите host", 400)
    try:
        ssh_port = int(port if port is not None else 22)
    except (TypeError, ValueError) as exc:
        raise ApiError("invalid_port", "Некорректный SSH-порт", 400) from exc
    if auth_type not in {"password", "key"}:
        raise ApiError("invalid_auth_type", "auth_type: password или key", 400)
    secret_password = password if auth_type == "password" else None
    secret_key = private_key if auth_type == "key" else None
    if auth_type == "password" and not secret_password:
        raise ApiError("missing_password", "Укажите SSH-пароль", 400)
    if auth_type == "key" and not secret_key:
        raise ApiError("missing_key", "Укажите приватный SSH-ключ", 400)
    try:
        return await ssh_preflight(
            host=clean_host,
            port=ssh_port,
            username=str(user or "root"),
            password=secret_password,
            private_key=secret_key,
        )
    except SSHConnectionError as exc:
        raise ApiError(exc.code, exc.message, 400) from exc


async def create_server(
    db: AsyncSession,
    *,
    secret_box: Any,
    actor: str,
    name: str,
    host: str,
    roles: str = "entry",
    region: str | None = None,
    auth_type: str = "password",
    password: str | None = None,
    private_key: str | None = None,
    ssh_port: Any = 22,
    ssh_user: str = "root",
    reality_target: str | None = None,
) -> dict:
    clean_name = str(name or "").strip()
    clean_host = str(host or "").strip()
    clean_region = str(region).strip() if region else None
    if not clean_name or not clean_host:
        raise ApiError("invalid_server", "name и host обязательны", 400)
    if roles not in ROLES:
        raise ApiError("invalid_roles", "roles: entry, exit или both", 400)
    if await db.scalar(select(Server.id).where(Server.name == clean_name)) is not None:
        raise ApiError("name_taken", "Сервер с таким именем уже существует", 409)
    if auth_type not in {"password", "key"}:
        raise ApiError("invalid_auth_type", "auth_type: password или key", 400)
    secret_value = password if auth_type == "password" else private_key
    if not secret_value:
        raise ApiError("missing_credentials", "Нужны SSH-креды", 400)
    try:
        port = int(ssh_port if ssh_port is not None else 22)
    except (TypeError, ValueError) as exc:
        raise ApiError("invalid_port", "Некорректный SSH-порт", 400) from exc
    server = Server(
        name=clean_name,
        host=clean_host,
        ssh_port=port,
        ssh_user=str(ssh_user or "root"),
        auth_type=auth_type,
        secret_enc=secret_box.encrypt(str(secret_value)),
        roles=roles,
        region=clean_region,
        status="new",
        base_dir="/root/config/vpn",
    )
    db.add(server)
    await db.flush()
    generated_private_key, public_key = generate_x25519()
    target = str(reality_target or "").strip().lower()
    if target:
        if not _REALITY_TARGET_RE.fullmatch(target) or "." not in target:
            raise ApiError(
                "invalid_reality_target",
                "reality_target: ожидается домен (например example.com)",
                400,
            )
        dest = target
    else:
        dest = REALITY_DESTS[0]
    db.add(
        ServerSecret(
            server_id=server.id,
            reality_private_key_enc=secret_box.encrypt(generated_private_key),
            reality_public_key=public_key,
            short_ids_json=[new_short_id()],
            interconnect_uuid_enc=secret_box.encrypt(new_uuid()),
            real_dest=dest,
            real_sni=dest,
        )
    )
    db.add(
        Event(
            kind="server_created",
            actor=actor,
            payload_json={"server_id": server.id, "roles": roles, "host": clean_host},
        )
    )
    job = await create_job(db, "provision", server_id=server.id)
    await db.commit()
    return {"server_id": server.id, "job_id": job.id, "status": server.status}


async def update_server(
    db: AsyncSession,
    server_id: int,
    payload: dict,
    *,
    actor: str,
) -> dict:
    server = await db.get(Server, server_id)
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    if "preferred_variant" in payload:
        value = str(payload["preferred_variant"])
        if variant_by_id(value) is None:
            raise ApiError(
                "invalid_variant",
                "preferred_variant: " + ", ".join(variant.id for variant in VARIANTS),
                400,
            )
        server.preferred_variant = value
        db.add(
            Event(
                kind="server_variant_changed",
                actor=actor,
                payload_json={"server_id": server.id, "preferred_variant": value},
            )
        )
    await db.commit()
    refreshed = await db.scalar(
        select(Server).options(selectinload(Server.secret)).where(Server.id == server_id)
    )
    assert refreshed is not None
    return server_dict(refreshed)


async def run_server_action(
    db: AsyncSession,
    server_id: int,
    action: str,
    *,
    actor: str,
) -> dict:
    server = await db.get(Server, server_id)
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    if action not in ACTIONS:
        raise ApiError("invalid_action", "action: " + ", ".join(sorted(ACTIONS)), 400)
    job = await create_job(
        db,
        ACTION_JOB_TYPES[action],
        server_id=server.id,
        payload={"action": action},
    )
    db.add(
        Event(
            kind="server_action",
            actor=actor,
            payload_json={"server_id": server.id, "action": action, "job_id": job.id},
        )
    )
    await db.commit()
    return {"job_id": job.id, "status": job.status}


async def delete_server(
    db: AsyncSession,
    server_id: int,
    *,
    actor: str,
    confirm_name: str = "",
    force: bool = False,
) -> dict:
    server = await db.get(Server, server_id)
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    if not force and confirm_name != server.name:
        raise ApiError("confirm_mismatch", "Введите точное имя сервера для подтверждения", 400)
    if force:
        await db.delete(server)
        db.add(
            Event(
                kind="server_force_deleted",
                actor=actor,
                payload_json={"server_id": server_id, "name": server.name},
            )
        )
        await db.commit()
        return {"deleted": True, "force": True}
    server.status = "delete_pending"
    job = await create_job(db, "uninstall", server_id=server.id)
    db.add(
        Event(
            kind="server_delete_requested",
            actor=actor,
            payload_json={"server_id": server_id, "job_id": job.id},
        )
    )
    await db.commit()
    return {"job_id": job.id, "status": "delete_pending"}


async def get_server_diagnostics(db: AsyncSession, server_id: int) -> dict:
    server = await db.get(Server, server_id)
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    event = await db.scalar(
        select(Event)
        .where(Event.kind == "agent_diagnose", Event.actor == f"server:{server_id}")
        .order_by(Event.id.desc())
        .limit(1)
    )
    return {
        "server_id": server_id,
        "status": server.status,
        "last_seen_at": server.last_seen_at.isoformat() if server.last_seen_at else None,
        "created_at": server.created_at.isoformat() if server.created_at else None,
        "host_fingerprint": server.host_fingerprint,
        "report": (event.payload_json or {}).get("report") if event else None,
    }
