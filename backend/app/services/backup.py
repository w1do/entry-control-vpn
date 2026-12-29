"""Logical JSON backup/restore of the panel control-plane state.

The backup contains all settings (servers, REALITY/SSH secrets, exits, site
rules, routing profile, clients, admin) but not metrics/audit history. Secrets
are decrypted and packed into a separate blob encrypted with a passphrase from
BACKUP_PASSPHRASE (scrypt + Fernet). On restore the blob is decrypted and
re-encrypted with the *current* ENCRYPTION_KEY, so the file is portable between
panel installations.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import datetime
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError
from app.core.config import Settings
from app.core.timeutils import utcnow
from app.models.auth import AuthSession, User
from app.models.ops import Job, JobEvent, MetricsBucket
from app.models.routing import (
    Client,
    Exit,
    RoutingProfile,
    RoutingRevision,
    SettingsGroup,
    SiteRule,
)
from app.models.servers import Server, ServerConfig, ServerSecret

BACKUP_KIND = "vpn-panel-backup"
BACKUP_VERSION = 1
MIN_PASSPHRASE_LEN = 8


class BackupError(ValueError):
    """Invalid backup file or passphrase."""


def backup_config(settings: Settings) -> dict[str, Any]:
    return {"configured": bool(settings.backup_passphrase), "min_length": MIN_PASSPHRASE_LEN}


def require_passphrase(settings: Settings) -> str:
    value = settings.backup_passphrase
    if not value:
        raise ApiError(
            "backup_not_configured",
            "Задайте BACKUP_PASSPHRASE в окружении панели, чтобы использовать backup",
            409,
        )
    return value


async def export_payload(db: AsyncSession, secret_box: Any, settings: Settings) -> dict[str, Any]:
    return await export_backup(
        db,
        secret_box,
        require_passphrase(settings),
        app_version=settings.version,
    )


async def import_payload(
    db: AsyncSession, secret_box: Any, settings: Settings, payload: dict[str, Any]
) -> dict[str, Any]:
    try:
        return await restore_backup(
            db,
            secret_box,
            require_passphrase(settings),
            payload,
            app_version=settings.version,
        )
    except BackupError as exc:
        raise ApiError("invalid_backup", str(exc), 400) from exc


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _fernet(passphrase: str, salt: bytes) -> Fernet:
    raw = hashlib.scrypt(passphrase.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return Fernet(base64.urlsafe_b64encode(raw))


def _decrypt_optional(box: Any, value: str | None) -> str | None:
    if not value:
        return None
    return box.decrypt(value)


async def export_backup(
    db: AsyncSession,
    secret_box: Any,
    passphrase: str,
    *,
    app_version: str,
) -> dict[str, Any]:
    if len(passphrase) < MIN_PASSPHRASE_LEN:
        raise BackupError("BACKUP_PASSPHRASE не задан или короче 8 символов")

    users = list((await db.scalars(select(User).order_by(User.id))).all())
    servers = list((await db.scalars(select(Server).order_by(Server.id))).all())
    server_secrets = list((await db.scalars(select(ServerSecret).order_by(ServerSecret.server_id))).all())
    exits = list((await db.scalars(select(Exit).order_by(Exit.id))).all())
    rules = list((await db.scalars(select(SiteRule).order_by(SiteRule.id))).all())
    clients = list((await db.scalars(select(Client).order_by(Client.id))).all())
    groups = list((await db.scalars(select(SettingsGroup).order_by(SettingsGroup.id))).all())
    profile = await db.get(RoutingProfile, 1)

    data: dict[str, Any] = {
        "users": [
            {
                "id": user.id,
                "email": user.email,
                "password_hash": user.password_hash,
                "must_change_password": user.must_change_password,
                "created_at": _iso(user.created_at),
                "last_login_at": _iso(user.last_login_at),
            }
            for user in users
        ],
        "servers": [
            {
                "id": server.id,
                "name": server.name,
                "host": server.host,
                "ssh_port": server.ssh_port,
                "ssh_user": server.ssh_user,
                "auth_type": server.auth_type,
                "host_fingerprint": server.host_fingerprint,
                "roles": server.roles,
                "region": server.region,
                "status": server.status,
                "agent_token_hash": server.agent_token_hash,
                "agent_version": server.agent_version,
                "xray_version": server.xray_version,
                "last_seen_at": _iso(server.last_seen_at),
                "degraded_reason": server.degraded_reason,
                "revision_id": None,
                "base_dir": server.base_dir,
                "created_at": _iso(server.created_at),
                "updated_at": _iso(server.updated_at),
            }
            for server in servers
        ],
        "server_secrets": [
            {
                "server_id": secret.server_id,
                "reality_public_key": secret.reality_public_key,
                "short_ids_json": list(secret.short_ids_json or []),
                "real_dest": secret.real_dest,
                "real_sni": secret.real_sni,
                "created_at": _iso(secret.created_at),
            }
            for secret in server_secrets
        ],
        "exits": [
            {
                "id": exit_row.id,
                "kind": exit_row.kind,
                "server_id": exit_row.server_id,
                "label": exit_row.label,
                "region": exit_row.region,
                "endpoint_host": exit_row.endpoint_host,
                "endpoint_port": exit_row.endpoint_port,
                "protocol": exit_row.protocol,
                "expected_exit_ip": exit_row.expected_exit_ip,
                "bandwidth_budget_bytes": exit_row.bandwidth_budget_bytes,
                "enabled": exit_row.enabled,
                "health": exit_row.health,
                "created_at": _iso(exit_row.created_at),
            }
            for exit_row in exits
        ],
        "site_rules": [
            {
                "id": rule.id,
                "name": rule.name,
                "match_type": rule.match_type,
                "values_json": list(rule.values_json or []),
                "allowed_exit_ids_json": list(rule.allowed_exit_ids_json or []),
                "group_id": rule.group_id,
                "preset_key": rule.preset_key,
                "enabled": rule.enabled,
                "position": rule.position,
                "created_at": _iso(rule.created_at),
                "updated_at": _iso(rule.updated_at),
            }
            for rule in rules
        ],
        "settings_groups": [
            {
                "id": group.id,
                "name": group.name,
                "description": group.description,
                "color": group.color,
                "tags_json": list(group.tags_json or []),
                "entry_server_id": group.entry_server_id,
                "exit_ids_json": list(group.exit_ids_json or []),
                "enabled": group.enabled,
                "created_at": _iso(group.created_at),
                "updated_at": _iso(group.updated_at),
            }
            for group in groups
        ],
        "clients": [
            {
                "id": client.id,
                "name": client.name,
                "uuid": client.uuid,
                "email_tag": client.email_tag,
                "enabled": client.enabled,
                "traffic_limit_bytes": client.traffic_limit_bytes,
                "group_id": client.group_id,
                "sub_token": client.sub_token,
                "created_at": _iso(client.created_at),
            }
            for client in clients
        ],
        "routing_profile": {
            "enabled": bool(profile.enabled) if profile else False,
            "default_exit_ids_json": list(profile.default_exit_ids_json or []) if profile else [],
        },
    }

    secrets: dict[str, Any] = {
        "servers": {
            str(server.id): {"secret_enc": _decrypt_optional(secret_box, server.secret_enc)}
            for server in servers
        },
        "server_secrets": {
            str(secret.server_id): {
                "reality_private_key": _decrypt_optional(secret_box, secret.reality_private_key_enc),
                "interconnect_uuid": _decrypt_optional(secret_box, secret.interconnect_uuid_enc),
            }
            for secret in server_secrets
        },
        "exits": {
            str(exit_row.id): {"secret_enc": _decrypt_optional(secret_box, exit_row.secret_enc)}
            for exit_row in exits
        },
    }

    salt = os.urandom(16)
    token = _fernet(passphrase, salt).encrypt(_canonical(secrets)).decode()
    checksum = hashlib.sha256(_canonical(data) + _canonical(secrets)).hexdigest()
    return {
        "kind": BACKUP_KIND,
        "version": BACKUP_VERSION,
        "created_at": utcnow().isoformat(),
        "app_version": app_version,
        "checksum": checksum,
        "data": data,
        "secrets": {"salt": base64.b64encode(salt).decode(), "token": token},
    }


async def restore_backup(
    db: AsyncSession,
    secret_box: Any,
    passphrase: str,
    payload: dict[str, Any],
    *,
    app_version: str,
) -> dict[str, Any]:
    if payload.get("kind") != BACKUP_KIND:
        raise BackupError("Это не backup панели (kind не совпадает)")
    if int(payload.get("version", 0)) != BACKUP_VERSION:
        raise BackupError(f"Неподдерживаемая версия backup: {payload.get('version')}")
    if len(passphrase) < MIN_PASSPHRASE_LEN:
        raise BackupError("BACKUP_PASSPHRASE не задан или короче 8 символов")
    try:
        salt = base64.b64decode(payload["secrets"]["salt"])
        secrets = json.loads(_fernet(passphrase, salt).decrypt(payload["secrets"]["token"]))
    except (KeyError, ValueError, InvalidToken) as exc:
        raise BackupError("Не удалось расшифровать секреты: неверная BACKUP_PASSPHRASE или повреждён файл") from exc
    data = payload.get("data")
    if not isinstance(data, dict):
        raise BackupError("В backup отсутствует секция data")
    checksum = hashlib.sha256(_canonical(data) + _canonical(secrets)).hexdigest()
    if payload.get("checksum") != checksum:
        raise BackupError("Контрольная сумма backup не совпадает — файл повреждён")

    # Replace control-plane entities; runtime history (metrics/jobs/audit) is
    # dropped so old FK rows cannot point at restored/removed servers.
    for model in (
        JobEvent,
        Job,
        MetricsBucket,
        ServerConfig,
        RoutingRevision,
        AuthSession,
        Exit,
        SiteRule,
        RoutingProfile,
        Client,
        SettingsGroup,
        ServerSecret,
        Server,
        User,
    ):
        await db.execute(delete(model))

    for user in data.get("users", []):
        db.add(
            User(
                id=user["id"],
                email=user["email"],
                password_hash=user["password_hash"],
                must_change_password=bool(user.get("must_change_password")),
                created_at=_dt(user.get("created_at")) or utcnow(),
                last_login_at=_dt(user.get("last_login_at")),
            )
        )
    for server in data.get("servers", []):
        secret = secrets.get("servers", {}).get(str(server["id"]), {})
        db.add(
            Server(
                id=server["id"],
                name=server["name"],
                host=server["host"],
                ssh_port=server["ssh_port"],
                ssh_user=server["ssh_user"],
                auth_type=server["auth_type"],
                secret_enc=secret_box.encrypt(secret["secret_enc"]) if secret.get("secret_enc") else None,
                host_fingerprint=server.get("host_fingerprint"),
                roles=server["roles"],
                agent_token_hash=server.get("agent_token_hash"),
                region=server.get("region"),
                status="offline",
                agent_version=server.get("agent_version"),
                xray_version=server.get("xray_version"),
                last_seen_at=None,
                degraded_reason="Восстановлено из backup — ожидание агента",
                revision_id=None,
                base_dir=server.get("base_dir") or "/root/config/vpn",
                created_at=_dt(server.get("created_at")) or utcnow(),
                updated_at=_dt(server.get("updated_at")) or utcnow(),
            )
        )
    await db.flush()
    for secret in data.get("server_secrets", []):
        plain = secrets.get("server_secrets", {}).get(str(secret["server_id"]), {})
        db.add(
            ServerSecret(
                server_id=secret["server_id"],
                reality_private_key_enc=secret_box.encrypt(plain["reality_private_key"])
                if plain.get("reality_private_key")
                else None,
                reality_public_key=secret.get("reality_public_key"),
                short_ids_json=list(secret.get("short_ids_json") or []),
                interconnect_uuid_enc=secret_box.encrypt(plain["interconnect_uuid"])
                if plain.get("interconnect_uuid")
                else None,
                real_dest=secret.get("real_dest"),
                real_sni=secret.get("real_sni"),
                created_at=_dt(secret.get("created_at")) or utcnow(),
            )
        )
    await db.flush()
    for exit_row in data.get("exits", []):
        plain = secrets.get("exits", {}).get(str(exit_row["id"]), {})
        db.add(
            Exit(
                id=exit_row["id"],
                kind=exit_row["kind"],
                server_id=exit_row.get("server_id"),
                label=exit_row["label"],
                region=exit_row.get("region"),
                endpoint_host=exit_row["endpoint_host"],
                endpoint_port=exit_row["endpoint_port"],
                protocol=exit_row["protocol"],
                secret_enc=secret_box.encrypt(plain["secret_enc"]) if plain.get("secret_enc") else None,
                expected_exit_ip=exit_row.get("expected_exit_ip"),
                bandwidth_budget_bytes=exit_row.get("bandwidth_budget_bytes"),
                used_bytes=0,
                enabled=bool(exit_row.get("enabled", True)),
                health="unknown",
                created_at=_dt(exit_row.get("created_at")) or utcnow(),
            )
        )
    for group in data.get("settings_groups", []):
        db.add(
            SettingsGroup(
                id=group["id"],
                name=group["name"],
                description=group.get("description"),
                color=group.get("color") or "#6366f1",
                tags_json=list(group.get("tags_json") or []),
                entry_server_id=group.get("entry_server_id"),
                exit_ids_json=list(group.get("exit_ids_json") or []),
                enabled=bool(group.get("enabled", True)),
                created_at=_dt(group.get("created_at")) or utcnow(),
                updated_at=_dt(group.get("updated_at")) or utcnow(),
            )
        )
    await db.flush()
    for rule in data.get("site_rules", []):
        db.add(
            SiteRule(
                id=rule["id"],
                name=rule["name"],
                match_type=rule["match_type"],
                values_json=list(rule.get("values_json") or []),
                allowed_exit_ids_json=list(rule.get("allowed_exit_ids_json") or []),
                group_id=rule.get("group_id"),
                preset_key=rule.get("preset_key"),
                enabled=bool(rule.get("enabled", True)),
                position=int(rule.get("position", 0)),
                created_at=_dt(rule.get("created_at")) or utcnow(),
                updated_at=_dt(rule.get("updated_at")) or utcnow(),
            )
        )
    profile = data.get("routing_profile") or {}
    db.add(
        RoutingProfile(
            id=1,
            enabled=bool(profile.get("enabled", False)),
            default_exit_ids_json=list(profile.get("default_exit_ids_json") or []),
        )
    )
    for client in data.get("clients", []):
        db.add(
            Client(
                id=client["id"],
                name=client["name"],
                uuid=client["uuid"],
                email_tag=client["email_tag"],
                enabled=bool(client.get("enabled", True)),
                traffic_limit_bytes=client.get("traffic_limit_bytes"),
                group_id=client.get("group_id"),
                sub_token=client["sub_token"],
                created_at=_dt(client.get("created_at")) or utcnow(),
            )
        )
    await db.commit()

    applied = False
    try:
        from app.services.routing_apply import auto_apply

        revision = await auto_apply(db, secret_box)
        applied = revision is not None
    except Exception:  # noqa: BLE001 - restore itself already succeeded
        applied = False

    return {
        "restored_at": utcnow().isoformat(),
        "backup_created_at": payload.get("created_at"),
        "backup_app_version": payload.get("app_version"),
        "counts": {
            "users": len(data.get("users", [])),
            "servers": len(data.get("servers", [])),
            "exits": len(data.get("exits", [])),
            "site_rules": len(data.get("site_rules", [])),
            "settings_groups": len(data.get("settings_groups", [])),
            "clients": len(data.get("clients", [])),
        },
        "routing_applied": applied,
        "relogin_required": True,
        "app_version": app_version,
    }
