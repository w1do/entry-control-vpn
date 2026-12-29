from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError
from app.compiler import CompileError, match_route
from app.models.routing import (
    Client,
    Exit,
    RoutingProfile,
    RoutingRevision,
    SettingsGroup,
    SiteRule,
)
from app.models.servers import ServerConfig, ServerSecret
from app.services import routing_apply
from app.services.jobs import create_job


async def default_profile(db: AsyncSession) -> RoutingProfile:
    profile = await db.get(RoutingProfile, 1)
    if profile is None:
        profile = RoutingProfile(id=1, default_exit_ids_json=[], enabled=False)
        db.add(profile)
        await db.commit()
    return profile


async def _spec_inputs(db: AsyncSession) -> tuple[
    list[Exit], list[SiteRule], list[SettingsGroup], list[Client], dict[int, ServerSecret]
]:
    exits = list((await db.scalars(select(Exit).order_by(Exit.id))).all())
    rules = list(
        (await db.scalars(select(SiteRule).order_by(SiteRule.position, SiteRule.id))).all()
    )
    groups = list((await db.scalars(select(SettingsGroup).order_by(SettingsGroup.id))).all())
    clients = list((await db.scalars(select(Client).order_by(Client.id))).all())
    secrets = routing_apply.all_secrets(list((await db.scalars(select(ServerSecret))).all()))
    return exits, rules, groups, clients, secrets


async def get_profile(db: AsyncSession, *, secret_box: Any) -> dict:
    profile = await default_profile(db)
    exits, rules, groups, clients, secrets = await _spec_inputs(db)
    spec = routing_apply.routing_spec(
        profile, exits, rules, secrets, secret_box, groups=groups, clients=clients
    )
    issues = routing_apply.profile_issues(spec)
    return {
        "enabled": profile.enabled,
        "default_exit_ids": list(profile.default_exit_ids),
        "updated_at": profile.updated_at.isoformat() if profile.updated_at else None,
        "issues": issues,
        "ready": profile.enabled and not issues,
        "exits": [
            {
                "id": exit.id,
                "label": exit.label,
                "region": exit.region,
                "kind": exit.kind,
                "enabled": exit.enabled,
                "health": exit.health,
            }
            for exit in exits
        ],
        "sites": [
            {
                "id": rule.id,
                "name": rule.name,
                "group_id": rule.group_id,
                "allowed_exit_ids": rule.allowed_exit_ids,
                "enabled": rule.enabled,
            }
            for rule in rules
        ],
        "groups": [
            {
                "id": group.id,
                "name": group.name,
                "exit_ids": group.exit_ids,
                "enabled": group.enabled,
                "client_count": sum(1 for client in clients if client.group_id == group.id),
            }
            for group in groups
        ],
    }


async def update_profile(db: AsyncSession, payload: dict[str, Any], *, secret_box: Any) -> dict:
    profile = await default_profile(db)
    exits, rules, groups, clients, secrets = await _spec_inputs(db)
    if "default_exit_ids" in payload:
        try:
            ids = tuple(int(value) for value in payload["default_exit_ids"])
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_default_exits", "default_exit_ids должны быть числами", 400) from exc
        known = {exit.id for exit in exits}
        unknown = [exit_id for exit_id in ids if exit_id not in known]
        if unknown:
            raise ApiError("unknown_exit", f"Неизвестные выходы: {unknown}", 400)
        profile.default_exit_ids_json = list(ids)
    if "enabled" in payload:
        profile.enabled = bool(payload["enabled"])
    await db.flush()
    spec = routing_apply.routing_spec(
        profile, exits, rules, secrets, secret_box, groups=groups, clients=clients
    )
    issues = routing_apply.profile_issues(spec)
    if profile.enabled and issues:
        await db.rollback()
        raise ApiError(
            "routing_not_ready",
            "Профиль не готов: " + "; ".join(issue["message"] for issue in issues),
            400,
            details={"issues": issues},
        )
    await db.commit()
    return {"enabled": profile.enabled, "default_exit_ids": list(profile.default_exit_ids), "issues": issues}


async def check_route(
    db: AsyncSession,
    payload: dict[str, Any],
    *,
    secret_box: Any,
    artifacts_dir: str | Path,
) -> dict:
    domain = str(payload.get("domain", "")).strip().lower()
    if not domain:
        raise ApiError("invalid_domain", "Укажите домен", 400)
    client_id = payload.get("client_id")
    client: Client | None = None
    if client_id not in (None, "", 0):
        try:
            client = await db.get(Client, int(client_id))
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_client", "client_id должен быть числом", 400) from exc
        if client is None:
            raise ApiError("client_not_found", "Клиент не найден", 404)
    profile = await default_profile(db)
    exits, rules, groups, clients, secrets = await _spec_inputs(db)
    spec = routing_apply.routing_spec(
        profile, exits, rules, secrets, secret_box, groups=groups, clients=clients
    )
    artifacts = Path(artifacts_dir)
    geodata_kwargs: dict[str, str] = {}
    if (artifacts / "geosite.dat").is_file():
        geodata_kwargs["geosite_path"] = str(artifacts / "geosite.dat")
    if (artifacts / "geoip.dat").is_file():
        geodata_kwargs["geoip_path"] = str(artifacts / "geoip.dat")
    decision = match_route(domain, spec, user=client.email_tag if client else None, **geodata_kwargs)
    result = dataclasses.asdict(decision)
    result["geodata"] = "exact" if geodata_kwargs else "heuristic"
    result["client_id"] = client.id if client else None
    result["client_name"] = client.name if client else None
    return result


async def apply_routing(db: AsyncSession, *, secret_box: Any) -> dict:
    try:
        revision = await routing_apply.create_revision(db, secret_box)
    except routing_apply.RoutingNotReady as exc:
        raise ApiError(
            "routing_not_ready",
            "Профиль не готов к применению",
            400,
            details={"issues": exc.issues},
        ) from exc
    except CompileError as exc:
        await db.rollback()
        raise ApiError("compile_failed", f"Ошибка генерации конфигурации: {exc}", 400) from exc
    job = await create_job(db, "apply", payload={"revision_id": revision.id})
    await db.commit()
    return {
        "revision_id": revision.id,
        "job_id": job.id,
        "servers": sorted(int(server_id) for server_id in revision.config_hashes_json),
        "hashes": revision.config_hashes_json,
    }


async def list_revisions(db: AsyncSession) -> list[dict]:
    rows = (await db.scalars(select(RoutingRevision).order_by(RoutingRevision.id.desc()))).all()
    return [
        {
            "id": row.id,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "applied_at": row.applied_at.isoformat() if row.applied_at else None,
            "status": row.status,
            "error": row.error,
            "hashes": row.config_hashes_json,
            "profile": row.profile_json,
        }
        for row in rows
    ]


async def get_revision(db: AsyncSession, revision_id: int) -> dict:
    row = await db.get(RoutingRevision, revision_id)
    if row is None:
        raise ApiError("revision_not_found", "Ревизия не найдена", 404)
    configs = list(
        (await db.scalars(select(ServerConfig).where(ServerConfig.revision_id == revision_id))).all()
    )
    return {
        "id": row.id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "applied_at": row.applied_at.isoformat() if row.applied_at else None,
        "status": row.status,
        "error": row.error,
        "hashes": row.config_hashes_json,
        "profile": row.profile_json,
        "configs": {str(config.server_id): config.config_json for config in configs},
    }
