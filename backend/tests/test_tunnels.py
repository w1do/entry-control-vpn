"""Panel-managed reverse SSH tunnels."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from cryptography.fernet import Fernet
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.crypto import SecretBox
from app.models.base import Base
from app.models.servers import Server
from app.services.tunnels import TunnelManager


class FakeListener:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeConnection:
    def __init__(self) -> None:
        self.commands: list[str] = []
        self.forwarded: tuple[str, int, str, int] | None = None
        self.listener: FakeListener | None = None
        self.closed = False
        self._closed = asyncio.Event()

    async def run(self, command, input=None, check=False, timeout=None):  # noqa: A002, ANN001
        self.commands.append(command)
        return SimpleNamespace(exit_status=0, stdout="", stderr="")

    async def forward_remote_port(self, listen_host, listen_port, dest_host, dest_port):  # noqa: ANN001
        self.forwarded = (listen_host, listen_port, dest_host, dest_port)
        self.listener = FakeListener()
        return self.listener

    async def wait_closed(self) -> None:
        await self._closed.wait()

    def close(self) -> None:
        self.closed = True
        self._closed.set()


class FakeConnector:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.connections: list[FakeConnection] = []

    async def __call__(self, **kwargs):  # noqa: ANN003
        self.calls.append(kwargs)
        conn = FakeConnection()
        self.connections.append(conn)
        return conn


async def _wait_for(predicate, timeout: float = 2.0) -> bool:  # noqa: ANN001
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return False


async def _setup():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        admin="admin@example.com",
        password="correct-horse-battery-staple",
        secret_key="test-secret-key-0123456789abcdef",
        encryption_key=Fernet.generate_key().decode(),
        public_base_url="http://127.0.0.1:18080",
        database_url="sqlite+aiosqlite://",
        session_cookie_secure=False,
        panel_tunnels_enabled=True,
        panel_listen_port=8000,
    )
    box = SecretBox(settings.encryption_key)
    async with factory() as db:
        db.add(
            Server(
                id=1,
                name="lv",
                host="203.0.113.10",
                ssh_port=22,
                ssh_user="root",
                auth_type="password",
                secret_enc=box.encrypt("ssh-password"),
                roles="both",
                status="online",
            )
        )
        await db.commit()
    connector = FakeConnector()
    manager = TunnelManager(settings, box, factory, connector=connector)
    return engine, factory, manager, connector


async def test_tunnel_opens_and_reports_up() -> None:
    engine, factory, manager, connector = await _setup()
    try:
        await manager.start()
        assert await _wait_for(lambda: (manager.status_for(1) or {}).get("state") == "up")

        assert connector.calls[0]["host"] == "203.0.113.10"
        assert connector.calls[0]["password"] == "ssh-password"
        assert connector.calls[0]["private_key"] is None

        connection = connector.connections[0]
        assert connection.forwarded == ("127.0.0.1", 18080, "127.0.0.1", 8000)
        assert any("18080" in command for command in connection.commands)

        snapshot = manager.snapshot()
        assert snapshot["enabled"] is True
        assert snapshot["remote_port"] == 18080
        assert snapshot["dest_port"] == 8000
        assert snapshot["servers"][0]["state"] == "up"
    finally:
        await manager.stop()
        await engine.dispose()


async def test_tunnel_is_removed_with_the_server() -> None:
    engine, factory, manager, connector = await _setup()
    try:
        await manager.start()
        assert await _wait_for(lambda: (manager.status_for(1) or {}).get("state") == "up")

        async with factory() as db:
            await db.execute(delete(Server).where(Server.id == 1))
            await db.commit()

        await manager._reconcile_once()
        assert manager.status_for(1) is None
        assert 1 not in manager._tasks
    finally:
        await manager.stop()
        await engine.dispose()


def test_tunnels_endpoint_disabled(client, auth) -> None:  # noqa: ANN001
    response = client.get("/api/v1/tunnels")
    assert response.status_code == 200
    assert response.json() == {
        "enabled": False,
        "remote_port": None,
        "dest_port": None,
        "servers": [],
    }
