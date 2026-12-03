"""JSON backup/restore round-trip."""

from __future__ import annotations

import asyncio

import pytest
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.crypto import SecretBox
from app.models.base import Base
from app.models.routing import Client, RoutingProfile, SettingsGroup, SiteRule
from app.models.servers import Server, ServerSecret
from app.services.backup import BackupError, export_backup, restore_backup

PASSPHRASE = "correct-horse-battery-staple"


def _seed(session) -> None:
    box = SecretBox(session.info["box"])
    session.add_all(
        [
            Server(
                id=1,
                name="nl",
                host="203.0.113.5",
                roles="entry",
                status="online",
                base_dir="/root/config/vpn",
                secret_enc=box.encrypt("ssh-password"),
            ),
            ServerSecret(
                server_id=1,
                reality_private_key_enc=box.encrypt("private-key"),
                reality_public_key="public-key",
                short_ids_json=["abcd1234"],
                interconnect_uuid_enc=box.encrypt("interconnect-uuid"),
                real_dest="example.com",
                real_sni="example.com",
            ),
            Client(
                id=1,
                name="den",
                uuid="11111111-2222-3333-4444-555555555555",
                email_tag="client-1@vpn",
                group_id=1,
                sub_token="subtoken",
            ),
            SettingsGroup(
                id=1,
                name="Клиент Дмитрий",
                color="#0ea5e9",
                tags_json=["vip"],
                entry_server_id=1,
                exit_ids_json=[2],
            ),
            SiteRule(
                id=1,
                name="anthropic",
                match_type="domain",
                values_json=["anthropic.com"],
                allowed_exit_ids_json=[2],
            ),
            RoutingProfile(id=1, enabled=True, default_exit_ids_json=[2]),
        ]
    )


async def _make_session(box_key: str):
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    session = factory()
    session.info["box"] = box_key
    return engine, session


def test_backup_roundtrip_restores_settings_and_reencrypts_secrets() -> None:
    async def scenario() -> None:
        box_key = Fernet.generate_key().decode()
        engine, source = await _make_session(box_key)
        async with source:
            _seed(source)
            await source.commit()
            payload = await export_backup(
                source,
                SecretBox(box_key),
                PASSPHRASE,
                app_version="0.1.0",
            )

        # Different instance key: restore must re-encrypt secrets with the new key.
        new_key = Fernet.generate_key().decode()
        engine2, target = await _make_session(new_key)
        async with target:
            summary = await restore_backup(
                target,
                SecretBox(new_key),
                PASSPHRASE,
                payload,
                app_version="0.1.0",
            )
            assert summary["counts"] == {
                "users": 0,
                "servers": 1,
                "exits": 0,
                "site_rules": 1,
                "settings_groups": 1,
                "clients": 1,
            }
            server = await target.get(Server, 1)
            secret = await target.get(ServerSecret, 1)
            client = await target.get(Client, 1)
            profile = await target.get(RoutingProfile, 1)
            assert server is not None and server.host == "203.0.113.5"
            assert SecretBox(new_key).decrypt(server.secret_enc) == "ssh-password"
            assert secret is not None
            assert SecretBox(new_key).decrypt(secret.reality_private_key_enc) == "private-key"
            assert SecretBox(new_key).decrypt(secret.interconnect_uuid_enc) == "interconnect-uuid"
            assert client is not None and client.uuid.endswith("5555")
            assert client.group_id == 1
            group = await target.get(SettingsGroup, 1)
            assert group is not None
            assert group.name == "Клиент Дмитрий"
            assert group.tags == ["vip"]
            assert group.exit_ids == [2]
            assert profile is not None and profile.enabled is True

        await engine.dispose()
        await engine2.dispose()

    asyncio.run(scenario())


def test_wrong_passphrase_is_rejected() -> None:
    async def scenario() -> None:
        box_key = Fernet.generate_key().decode()
        engine, source = await _make_session(box_key)
        async with source:
            _seed(source)
            await source.commit()
            payload = await export_backup(
                source, SecretBox(box_key), PASSPHRASE, app_version="0.1.0"
            )
        engine2, target = await _make_session(box_key)
        async with target:
            with pytest.raises(BackupError):
                await restore_backup(
                    target, SecretBox(box_key), "wrong-passphrase", payload, app_version="0.1.0"
                )
        await engine.dispose()
        await engine2.dispose()

    asyncio.run(scenario())
