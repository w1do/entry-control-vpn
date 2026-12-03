from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_csrf
from app.api.errors import ApiError
from app.core.db import get_session
from app.models.routing import Client, Exit, SettingsGroup, SiteRule
from app.models.servers import Server
from app.services.routing_apply import auto_apply

router = APIRouter(prefix="/api/v1/groups", tags=["groups"])

_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_TAGS = 12
MAX_TAG_LEN = 32
DEFAULT_COLOR = "#6366f1"


def _normalize_tags(raw: object) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ApiError("invalid_tags", "Теги должны быть списком строк", 400)
    tags: list[str] = []
    for item in raw:
        value = str(item).strip()
        if not value:
            continue
        if len(value) > MAX_TAG_LEN:
            raise ApiError("invalid_tags", f"Тег длиннее {MAX_TAG_LEN} символов", 400)
        if value not in tags:
            tags.append(value)
    if len(tags) > MAX_TAGS:
        raise ApiError("invalid_tags", f"Не больше {MAX_TAGS} тегов на группу", 400)
    return tags


def _normalize_color(raw: object) -> str:
    if raw is None or str(raw).strip() == "":
        return DEFAULT_COLOR
    value = str(raw).strip()
    if not _COLOR_RE.match(value):
        raise ApiError("invalid_color", "Цвет группы: hex-код вида #6366f1", 400)
    return value


def _normalize_exit_ids(raw: object) -> list[int]:
    if not isinstance(raw, list):
        raise ApiError("invalid_exits", "exit_ids должен быть списком", 400)
    result: list[int] = []
    for item in raw:
        try:
            exit_id = int(item)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_exits", "exit_ids должны быть числами", 400) from exc
        if exit_id not in result:
            result.append(exit_id)
    return result


def _normalize_server_ids(raw: object) -> list[int]:
    if not isinstance(raw, list):
        raise ApiError("invalid_servers", "server_ids должен быть списком", 400)
    result: list[int] = []
    for item in raw:
        try:
            server_id = int(item)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_servers", "server_ids должны быть числами", 400) from exc
        if server_id not in result:
            result.append(server_id)
    return result


def _normalize_client_ids(raw: object) -> list[int]:
    if not isinstance(raw, list):
        raise ApiError("invalid_clients", "client_ids должен быть списком", 400)
    result: list[int] = []
    for item in raw:
        try:
            client_id = int(item)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_clients", "client_ids должны быть числами", 400) from exc
        if client_id not in result:
            result.append(client_id)
    return result


async def _validate_entry_server(db: AsyncSession, server_id: int | None) -> Server | None:
    if server_id is None:
        return None
    server = await db.get(Server, server_id)
    if server is None or server.roles not in {"entry", "both"}:
        raise ApiError("invalid_entry", "Entry-узел должен иметь роль entry или both", 400)
    return server


async def _validate_exits(db: AsyncSession, exit_ids: list[int]) -> list[Exit]:
    if not exit_ids:
        return []
    rows = list((await db.scalars(select(Exit).where(Exit.id.in_(exit_ids)))).all())
    by_id = {row.id: row for row in rows}
    missing = [exit_id for exit_id in exit_ids if exit_id not in by_id]
    if missing:
        raise ApiError("unknown_exit", f"Неизвестные выходы: {missing}", 400)
    return [by_id[exit_id] for exit_id in exit_ids]


async def _validate_servers(db: AsyncSession, server_ids: list[int]) -> list[Server]:
    if not server_ids:
        return []
    rows = list((await db.scalars(select(Server).where(Server.id.in_(server_ids)))).all())
    by_id = {row.id: row for row in rows}
    missing = [server_id for server_id in server_ids if server_id not in by_id]
    if missing:
        raise ApiError("unknown_server", f"Неизвестные серверы: {missing}", 400)
    return [by_id[server_id] for server_id in server_ids]


async def _derived_exit_ids(db: AsyncSession, server_ids: list[int]) -> list[int]:
    if not server_ids:
        return []
    rows = list(
        (await db.scalars(select(Exit).where(Exit.server_id.in_(server_ids)).order_by(Exit.id))).all()
    )
    order = {server_id: index for index, server_id in enumerate(server_ids)}
    rows.sort(key=lambda row: order.get(int(row.server_id or 0), 10**9))
    return [row.id for row in rows if row.kind == "node"]


async def _validate_clients(db: AsyncSession, client_ids: list[int]) -> list[Client]:
    if not client_ids:
        return []
    rows = list((await db.scalars(select(Client).where(Client.id.in_(client_ids)))).all())
    by_id = {row.id: row for row in rows}
    missing = [client_id for client_id in client_ids if client_id not in by_id]
    if missing:
        raise ApiError("unknown_client", f"Неизвестные клиенты: {missing}", 400)
    return [by_id[client_id] for client_id in client_ids]


def _server_summary(server: Server) -> dict[str, Any]:
    return {
        "id": server.id,
        "name": server.name,
        "host": server.host,
        "roles": server.roles,
        "region": server.region,
        "status": server.status,
    }


def _exit_summary(exit_row: Exit) -> dict[str, Any]:
    return {
        "id": exit_row.id,
        "label": exit_row.label,
        "server_id": exit_row.server_id,
        "region": exit_row.region,
        "kind": exit_row.kind,
        "enabled": exit_row.enabled,
        "health": exit_row.health,
    }


def _group_dict(
    group: SettingsGroup,
    *,
    entry: Server | None = None,
    exits: list[Exit] | None = None,
    clients: list[Client] | None = None,
    servers: list[Server] | None = None,
) -> dict[str, Any]:
    return {
        "id": group.id,
        "name": group.name,
        "description": group.description,
        "color": group.color,
        "tags": group.tags,
        "server_ids": group.server_ids,
        "servers": [_server_summary(server) for server in (servers or [])],
        "entry_server_id": group.entry_server_id,
        "entry_server_name": entry.name if entry else None,
        "entry_server_region": entry.region if entry else None,
        "exit_ids": group.exit_ids,
        "exits": [_exit_summary(row) for row in (exits or [])],
        "clients": [
            {
                "id": client.id,
                "name": client.name,
                "email_tag": client.email_tag,
                "enabled": client.enabled,
            }
            for client in sorted((clients or []), key=lambda item: item.id)
        ],
        "enabled": group.enabled,
        "created_at": group.created_at.isoformat() if group.created_at else None,
        "updated_at": group.updated_at.isoformat() if group.updated_at else None,
    }


async def _group_payload(db: AsyncSession, group: SettingsGroup) -> dict[str, Any]:
    entry = await db.get(Server, group.entry_server_id) if group.entry_server_id else None
    servers_by_id = {
        server.id: server
        for server in (await db.scalars(select(Server).where(Server.id.in_(group.server_ids)))).all()
    } if group.server_ids else {}
    group_servers = [
        servers_by_id[server_id] for server_id in group.server_ids if server_id in servers_by_id
    ]
    exit_rows = list((await db.scalars(select(Exit).order_by(Exit.id))).all())
    exits_by_id = {row.id: row for row in exit_rows}
    exits = [exits_by_id[exit_id] for exit_id in group.exit_ids if exit_id in exits_by_id]
    clients = list(
        (await db.scalars(select(Client).where(Client.group_id == group.id).order_by(Client.id))).all()
    )
    return _group_dict(
        group, entry=entry, exits=exits, clients=clients, servers=group_servers
    )


async def _group_or_404(db: AsyncSession, group_id: int) -> SettingsGroup:
    group = await db.get(SettingsGroup, group_id)
    if group is None:
        raise ApiError("group_not_found", "Группа настроек не найдена", 404)
    return group


async def _ensure_name_free(db: AsyncSession, name: str, group_id: int | None = None) -> None:
    stmt = select(SettingsGroup.id).where(SettingsGroup.name == name)
    if group_id is not None:
        stmt = stmt.where(SettingsGroup.id != group_id)
    if await db.scalar(stmt) is not None:
        raise ApiError("name_taken", "Группа с таким названием уже существует", 409)


@router.get("")
async def list_groups(
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> list[dict]:
    groups = list((await db.scalars(select(SettingsGroup).order_by(SettingsGroup.name, SettingsGroup.id))).all())
    clients = list((await db.scalars(select(Client).order_by(Client.id))).all())
    exits = list((await db.scalars(select(Exit).order_by(Exit.id))).all())
    servers = {server.id: server for server in (await db.scalars(select(Server))).all()}
    exits_by_id = {row.id: row for row in exits}
    servers_by_group: dict[int, list[Server]] = {
        group.id: [servers[server_id] for server_id in group.server_ids if server_id in servers]
        for group in groups
    }
    clients_by_group: dict[int, list[Client]] = {}
    for client in clients:
        if client.group_id is not None:
            clients_by_group.setdefault(int(client.group_id), []).append(client)
    result = []
    for group in groups:
        selected = [exits_by_id[exit_id] for exit_id in group.exit_ids if exit_id in exits_by_id]
        result.append(
            _group_dict(
                group,
                entry=servers.get(group.entry_server_id or -1),
                exits=selected,
                clients=clients_by_group.get(group.id, []),
                servers=servers_by_group.get(group.id, []),
            )
        )
    return result


@router.get("/{group_id}")
async def get_group(
    group_id: int,
    auth: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_session),
) -> dict:
    group = await _group_or_404(db, group_id)
    return await _group_payload(db, group)


@router.post("", status_code=201)
async def create_group(
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    name = str(payload.get("name", "")).strip()
    if not name:
        raise ApiError("invalid_name", "Название группы обязательно", 400)
    await _ensure_name_free(db, name)
    server_ids = _normalize_server_ids(payload.get("server_ids", []))
    group_servers = await _validate_servers(db, server_ids)
    entry_server_id = payload.get("entry_server_id")
    if entry_server_id in ("", None):
        derived_entry = next(
            (server for server in group_servers if server.roles in {"entry", "both"}), None
        )
        entry_server_id = derived_entry.id if derived_entry else None
    else:
        try:
            entry_server_id = int(entry_server_id)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_entry", "entry_server_id должен быть числом", 400) from exc
        await _validate_entry_server(db, entry_server_id)
    if "exit_ids" in payload:
        exit_ids = _normalize_exit_ids(payload["exit_ids"])
    else:
        exit_ids = await _derived_exit_ids(db, server_ids)
    await _validate_exits(db, exit_ids)
    client_ids = _normalize_client_ids(payload.get("client_ids", []))
    clients = await _validate_clients(db, client_ids)

    group = SettingsGroup(
        name=name,
        description=(str(payload.get("description", "")).strip() or None),
        color=_normalize_color(payload.get("color")),
        tags_json=_normalize_tags(payload.get("tags", [])),
        server_ids_json=server_ids,
        entry_server_id=entry_server_id,
        exit_ids_json=exit_ids,
        enabled=bool(payload.get("enabled", True)),
    )
    db.add(group)
    await db.flush()
    for client in clients:
        client.group_id = group.id
    await db.commit()
    await auto_apply(db, request.app.state.secret_box)
    return await _group_payload(db, group)


@router.patch("/{group_id}")
async def update_group(
    group_id: int,
    payload: dict,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> dict:
    group = await _group_or_404(db, group_id)
    if "name" in payload:
        name = str(payload["name"]).strip()
        if not name:
            raise ApiError("invalid_name", "Название группы обязательно", 400)
        await _ensure_name_free(db, name, group_id)
        group.name = name
    if "description" in payload:
        group.description = str(payload["description"]).strip() or None
    if "color" in payload:
        group.color = _normalize_color(payload["color"])
    if "tags" in payload:
        group.tags_json = _normalize_tags(payload["tags"])
    if "server_ids" in payload:
        server_ids = _normalize_server_ids(payload["server_ids"])
        group_servers = await _validate_servers(db, server_ids)
        group.server_ids_json = server_ids
        if "entry_server_id" not in payload:
            derived_entry = next(
                (server for server in group_servers if server.roles in {"entry", "both"}), None
            )
            group.entry_server_id = derived_entry.id if derived_entry else None
        if "exit_ids" not in payload:
            group.exit_ids_json = await _derived_exit_ids(db, server_ids)
    if "entry_server_id" in payload:
        raw = payload["entry_server_id"]
        if raw in ("", None):
            group.entry_server_id = None
        else:
            try:
                entry_server_id = int(raw)
            except (TypeError, ValueError) as exc:
                raise ApiError("invalid_entry", "entry_server_id должен быть числом", 400) from exc
            await _validate_entry_server(db, entry_server_id)
            group.entry_server_id = entry_server_id
    if "exit_ids" in payload:
        exit_ids = _normalize_exit_ids(payload["exit_ids"])
        await _validate_exits(db, exit_ids)
        group.exit_ids_json = exit_ids
    if "enabled" in payload:
        group.enabled = bool(payload["enabled"])
    if "client_ids" in payload:
        client_ids = _normalize_client_ids(payload["client_ids"])
        selected = await _validate_clients(db, client_ids)
        current = list(
            (await db.scalars(select(Client).where(Client.group_id == group.id))).all()
        )
        selected_ids = {client.id for client in selected}
        for client in current:
            if client.id not in selected_ids:
                client.group_id = None
        for client in selected:
            client.group_id = group.id
    await db.commit()
    await auto_apply(db, request.app.state.secret_box)
    return await _group_payload(db, group)


@router.delete("/{group_id}", status_code=204)
async def delete_group(
    group_id: int,
    request: Request,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> Response:
    group = await _group_or_404(db, group_id)
    members = list((await db.scalars(select(Client).where(Client.group_id == group.id))).all())
    for client in members:
        client.group_id = None
    await db.execute(delete(SiteRule).where(SiteRule.group_id == group.id))
    await db.delete(group)
    await db.commit()
    await auto_apply(db, request.app.state.secret_box)
    return Response(status_code=204)
