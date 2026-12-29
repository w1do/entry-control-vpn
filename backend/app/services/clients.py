from __future__ import annotations

import io
import json
from datetime import timedelta
from typing import Any, Literal

import segno
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError
from app.compiler.transports import variant_by_id
from app.core.security import new_token, new_uuid
from app.core.timeutils import utcnow
from app.models.ops import MetricsBucket
from app.models.routing import Client, Exit, RoutingProfile, SettingsGroup
from app.models.servers import Server, ServerSecret
from app.services.entry_health import pick_variant
from app.services.links import (
    build_connection_variants,
    build_entry_endpoint,
    build_smart_profile,
    build_vless_url,
    endpoint_for_variant,
)
from app.services.routing_apply import auto_apply


async def _entry_server(
    db: AsyncSession, server_id: int | None, client: Client | None = None
) -> tuple[Server, ServerSecret]:
    stmt = select(Server, ServerSecret).join(ServerSecret, ServerSecret.server_id == Server.id)
    if server_id is not None:
        stmt = stmt.where(Server.id == server_id)
    elif client is not None and client.group_id is not None:
        group = await db.get(SettingsGroup, client.group_id)
        if group is not None and group.entry_server_id is not None:
            stmt = stmt.where(Server.id == group.entry_server_id)
    stmt = stmt.where(Server.roles.in_(["entry", "both"])).order_by(Server.id)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise ApiError("entry_unavailable", "Нет entry-узла с настроенными ключами REALITY", 409)
    server, secret = row
    return server, secret


async def client_or_404(db: AsyncSession, client_id: int) -> Client:
    client = await db.get(Client, client_id)
    if client is None:
        raise ApiError("client_not_found", "Клиент не найден", 404)
    return client


def group_dict_min(group: SettingsGroup) -> dict:
    return {
        "id": group.id,
        "name": group.name,
        "color": group.color,
        "tags": group.tags,
        "entry_server_id": group.entry_server_id,
        "exit_ids": group.exit_ids,
    }


def client_dict(
    client: Client,
    *,
    last_seen_at: str | None = None,
    group: SettingsGroup | None = None,
) -> dict:
    return {
        "id": client.id,
        "name": client.name,
        "uuid": client.uuid,
        "email_tag": client.email_tag,
        "enabled": client.enabled,
        "traffic_limit_bytes": client.traffic_limit_bytes,
        "group_id": client.group_id,
        "group_name": group.name if group else None,
        "group_color": group.color if group else None,
        "group_tags": group.tags if group else [],
        "group_entry_server_id": group.entry_server_id if group else None,
        "sub_token": client.sub_token,
        "last_seen_at": last_seen_at,
        "created_at": client.created_at.isoformat() if client.created_at else None,
    }


async def _group_from_payload(db: AsyncSession, raw: object) -> SettingsGroup | None:
    if raw in (None, "", 0):
        return None
    try:
        group_id = int(raw)
    except (TypeError, ValueError) as exc:
        raise ApiError("invalid_group", "group_id должен быть числом", 400) from exc
    group = await db.get(SettingsGroup, group_id)
    if group is None:
        raise ApiError("group_not_found", "Группа настроек не найдена", 404)
    return group


async def list_clients(db: AsyncSession) -> list[dict]:
    rows = (await db.scalars(select(Client).order_by(Client.id))).all()
    groups = {
        group.id: group
        for group in (await db.scalars(select(SettingsGroup))).all()
    }
    totals: dict[int, int] = {}
    traffic = await db.execute(
        select(MetricsBucket.client_id, func.sum(MetricsBucket.up_bytes + MetricsBucket.down_bytes))
        .where(MetricsBucket.client_id.is_not(None))
        .group_by(MetricsBucket.client_id)
    )
    for client_id, total in traffic.all():
        totals[int(client_id)] = int(total or 0)
    last_seen: dict[int, str] = {}
    seen_rows = await db.execute(
        select(MetricsBucket.client_id, func.max(MetricsBucket.bucket_ts))
        .where(MetricsBucket.client_id.is_not(None))
        .group_by(MetricsBucket.client_id)
    )
    for client_id, ts in seen_rows.all():
        if ts is not None:
            last_seen[int(client_id)] = ts.isoformat()
    result = []
    for client in rows:
        item = client_dict(
            client,
            last_seen_at=last_seen.get(client.id),
            group=groups.get(client.group_id) if client.group_id else None,
        )
        item["traffic_bytes"] = totals.get(client.id, 0)
        result.append(item)
    return result


async def get_client_view(db: AsyncSession, client_id: int) -> dict:
    client = await client_or_404(db, client_id)
    total = await db.scalar(
        select(func.sum(MetricsBucket.up_bytes + MetricsBucket.down_bytes)).where(
            MetricsBucket.client_id == client.id
        )
    )
    last_seen = await db.scalar(
        select(func.max(MetricsBucket.bucket_ts)).where(MetricsBucket.client_id == client.id)
    )
    group = await db.get(SettingsGroup, client.group_id) if client.group_id else None
    payload = client_dict(
        client,
        last_seen_at=last_seen.isoformat() if last_seen is not None else None,
        group=group,
    )
    payload["traffic_bytes"] = int(total or 0)
    return payload


async def create_client(db: AsyncSession, payload: dict, secret_box: Any) -> dict:
    name = str(payload.get("name", "")).strip()
    if not name:
        raise ApiError("invalid_name", "Имя клиента обязательно", 400)
    existing = await db.scalar(select(Client).where(Client.name == name))
    if existing is not None:
        raise ApiError("name_taken", "Клиент с таким именем уже существует", 409)
    limit = payload.get("traffic_limit_bytes")
    if limit is not None:
        try:
            limit = int(limit)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_limit", "Лимит трафика должен быть числом", 400) from exc
        if limit <= 0:
            raise ApiError("invalid_limit", "Лимит трафика должен быть положительным", 400)
    group = await _group_from_payload(db, payload.get("group_id"))
    client = Client(
        name=name,
        uuid=new_uuid(),
        email_tag=f"pending-{new_token(6)}",
        enabled=True,
        traffic_limit_bytes=limit,
        group_id=group.id if group else None,
        sub_token=new_token(24),
    )
    db.add(client)
    await db.flush()
    client.email_tag = f"client-{client.id}@vpn"
    await db.commit()
    await auto_apply(db, secret_box)
    return client_dict(client, group=group)


async def update_client(
    db: AsyncSession, client_id: int, payload: dict, secret_box: Any
) -> dict:
    client = await client_or_404(db, client_id)
    if "name" in payload:
        name = str(payload["name"]).strip()
        if not name:
            raise ApiError("invalid_name", "Имя клиента обязательно", 400)
        duplicate = await db.scalar(select(Client).where(Client.name == name, Client.id != client_id))
        if duplicate is not None:
            raise ApiError("name_taken", "Клиент с таким именем уже существует", 409)
        client.name = name
    if "enabled" in payload:
        client.enabled = bool(payload["enabled"])
    if "traffic_limit_bytes" in payload:
        raw = payload["traffic_limit_bytes"]
        if raw is None:
            client.traffic_limit_bytes = None
        else:
            client.traffic_limit_bytes = int(raw)
    group = await db.get(SettingsGroup, client.group_id) if client.group_id else None
    if "group_id" in payload:
        group = await _group_from_payload(db, payload.get("group_id"))
        client.group_id = group.id if group else None
    await db.commit()
    await auto_apply(db, secret_box)
    return client_dict(client, group=group)


async def delete_client(db: AsyncSession, client_id: int, secret_box: Any) -> None:
    client = await client_or_404(db, client_id)
    await db.delete(client)
    await db.commit()
    await auto_apply(db, secret_box)


async def client_link(
    db: AsyncSession, client_id: int, *, server_id: int | None = None
) -> dict:
    client = await client_or_404(db, client_id)
    server, secret = await _entry_server(db, server_id, client)
    variant = pick_variant(server)
    endpoint = build_entry_endpoint(server, secret, client, variant=variant)
    return {
        "url": build_vless_url(endpoint, label=client.name, variant=variant),
        "server_id": server.id,
        "server_name": server.name,
        "mode": "vless",
        "variant": variant.id,
        "port": variant.port,
    }


async def client_connection(
    db: AsyncSession,
    client_id: int,
    *,
    server_id: int | None = None,
    public_base_url: str,
) -> dict:
    client = await client_or_404(db, client_id)
    server, secret = await _entry_server(db, server_id, client)
    base = public_base_url.rstrip("/")
    group = await db.get(SettingsGroup, client.group_id) if client.group_id else None
    profile = await db.get(RoutingProfile, 1)
    default_ids = list(group.exit_ids) if group and group.exit_ids else (
        list(profile.default_exit_ids) if profile else []
    )
    default_exits: list[dict] = []
    if default_ids:
        rows = (await db.scalars(select(Exit).where(Exit.id.in_(default_ids)).order_by(Exit.id))).all()
        default_exits = [
            {"id": row.id, "label": row.label, "region": row.region, "health": row.health}
            for row in rows
        ]
    effective = pick_variant(server)
    return {
        "server_id": server.id,
        "server_name": server.name,
        "host": server.host,
        "preferred_variant": server.preferred_variant or "tcp-vision",
        "effective_variant": effective.id,
        "effective_port": effective.port,
        "variants": build_connection_variants(server, secret, client),
        "default_exits": default_exits,
        "group": group_dict_min(group) if group else None,
        "smart": {"subscription_url": f"{base}/sub/{client.sub_token}"},
    }


async def client_qr(
    db: AsyncSession,
    client_id: int,
    *,
    server_id: int | None = None,
    mode: Literal["smart", "vless"] = "vless",
    variant: str | None = None,
    public_base_url: str,
) -> str:
    client = await client_or_404(db, client_id)
    server, secret = await _entry_server(db, server_id, client)
    endpoint = build_entry_endpoint(server, secret, client)
    if mode == "smart":
        base = public_base_url.rstrip("/")
        value = f"{base}/sub/{client.sub_token}"
    else:
        selected = variant_by_id(variant) if variant else None
        if variant is not None and selected is None:
            raise ApiError("unknown_variant", f"Неизвестный вариант подключения: {variant}", 400)
        if selected is None:
            selected = pick_variant(server)
        value = build_vless_url(
            endpoint_for_variant(endpoint, selected), label=client.name, variant=selected
        )
    qr = segno.make(value, error="m")
    buffer = io.BytesIO()
    qr.save(buffer, kind="svg", scale=6, border=2, dark="#000000", light="#ffffff")
    return buffer.getvalue().decode("utf-8")


async def client_profile(
    db: AsyncSession,
    client_id: int,
    *,
    mode: Literal["smart", "vless"] = "smart",
    server_id: int | None = None,
) -> dict:
    client = await client_or_404(db, client_id)
    server, secret = await _entry_server(db, server_id, client)
    if mode == "vless":
        variant = pick_variant(server)
        endpoint = build_entry_endpoint(server, secret, client, variant=variant)
        return {
            "mode": "vless",
            "url": build_vless_url(endpoint, label=client.name, variant=variant),
        }
    tcp_endpoint = build_entry_endpoint(
        server, secret, client, variant=pick_variant(server, tcp_only=True)
    )
    return {
        "mode": "smart",
        "profile": build_smart_profile(tcp_endpoint, profile_title=client.name),
    }


def profile_body(profile: dict) -> str:
    if profile["mode"] == "vless":
        return str(profile["url"])
    return json.dumps(profile["profile"], ensure_ascii=False, indent=2)


async def client_stats(db: AsyncSession, client_id: int) -> dict:
    client = await client_or_404(db, client_id)
    now = utcnow()
    result: dict[str, int] = {}
    for label, delta in (
        ("24h", timedelta(hours=24)),
        ("7d", timedelta(days=7)),
        ("30d", timedelta(days=30)),
    ):
        total = await db.scalar(
            select(func.sum(MetricsBucket.up_bytes + MetricsBucket.down_bytes)).where(
                MetricsBucket.client_id == client.id,
                MetricsBucket.bucket_ts >= now - delta,
            )
        )
        result[label] = int(total or 0)
    return {"client_id": client.id, "traffic": result, "traffic_limit_bytes": client.traffic_limit_bytes}
