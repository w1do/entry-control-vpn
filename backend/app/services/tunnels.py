"""Reverse SSH tunnels managed by the panel itself.

Each node's agent talks to ``PUBLIC_BASE_URL`` (usually
``http://127.0.0.1:18080``) through a reverse SSH tunnel opened from the panel.
Historically that tunnel lived outside the panel (``start-panel.sh``), which
made a fresh install incomplete until someone copied an SSH key and started a
script. This manager opens the tunnels from inside the panel using the SSH
credentials already stored (encrypted) for every server, so a restored backup
is enough to bring the fleet back online.

Disabled by default (``PANEL_TUNNELS_ENABLED=false``); the standalone Docker
stack turns it on.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.crypto import SecretBox
from app.core.logging import get_logger
from app.models.base import utcnow
from app.models.servers import Server
from app.services import ssh

log = get_logger("app.services.tunnels")

RECONCILE_INTERVAL = 5.0
MIN_BACKOFF = 5.0
MAX_BACKOFF = 60.0
CONNECT_TIMEOUT = 15.0

# Same cleanup the external tunnel script used: an abruptly closed SSH session
# can leave sshd holding the remote port for minutes, which blocks the next
# attempt with "remote port forwarding failed".
CLEANUP_TEMPLATE = (
    'pids=$(ss -lntp 2>/dev/null | grep ":{port} " | grep -o "pid=[0-9]*" '
    "| cut -d= -f2 | sort -u); [ -n \"$pids\" ] && kill -9 $pids; true"
)

Connector = Callable[..., Awaitable[Any]]


def snapshot(app_state: Any) -> dict[str, Any]:
    manager = getattr(app_state, "tunnel_manager", None)
    if manager is None:
        return {"enabled": False, "remote_port": None, "dest_port": None, "servers": []}
    return manager.snapshot()


@dataclass
class TunnelStatus:
    server_id: int
    name: str
    host: str
    state: str = "pending"  # pending | connecting | up | retrying | stopped
    detail: str = ""
    since: datetime = field(default_factory=utcnow)
    connected_at: datetime | None = None

    def mark(self, state: str, detail: str = "") -> None:
        if state != self.state:
            self.since = utcnow()
            if state == "up":
                self.connected_at = utcnow()
        self.state = state
        self.detail = detail[:300]

    def as_dict(self) -> dict[str, Any]:
        return {
            "server_id": self.server_id,
            "name": self.name,
            "host": self.host,
            "state": self.state,
            "detail": self.detail,
            "since": self.since.isoformat(),
            "connected_at": self.connected_at.isoformat() if self.connected_at else None,
        }


class TunnelManager:
    """Maintains one reverse tunnel per server, reconnecting forever."""

    def __init__(
        self,
        settings: Settings,
        secret_box: SecretBox,
        session_factory: async_sessionmaker[AsyncSession],
        connector: Connector | None = None,
    ) -> None:
        self.settings = settings
        self.secret_box = secret_box
        self.session_factory = session_factory
        self.connector = connector or ssh.connect
        self.remote_port = settings.panel_tunnels_remote_port
        self.dest_port = settings.panel_listen_port
        self._tasks: dict[int, asyncio.Task[None]] = {}
        self._status: dict[int, TunnelStatus] = {}
        self._reconciler: asyncio.Task[None] | None = None
        self._stopping = False

    async def start(self) -> None:
        if self._reconciler is not None:
            return
        self._stopping = False
        self._reconciler = asyncio.create_task(self._reconcile_loop(), name="tunnels-reconcile")
        log.info(
            "tunnel_manager_started",
            extra={"data": {"remote_port": self.remote_port, "dest_port": self.dest_port}},
        )

    async def stop(self) -> None:
        self._stopping = True
        if self._reconciler is not None:
            self._reconciler.cancel()
            try:
                await self._reconciler
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._reconciler = None
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        for status in self._status.values():
            status.mark("stopped", "panel stopped")

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "remote_port": self.remote_port,
            "dest_port": self.dest_port,
            "servers": [status.as_dict() for status in sorted(self._status.values(), key=lambda s: s.server_id)],
        }

    def status_for(self, server_id: int) -> dict[str, Any] | None:
        status = self._status.get(server_id)
        return status.as_dict() if status is not None else None

    # -- internals ---------------------------------------------------------

    async def _reconcile_loop(self) -> None:
        while not self._stopping:
            try:
                await self._reconcile_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the loop alive
                log.exception("tunnel_reconcile_failed")
            await asyncio.sleep(RECONCILE_INTERVAL)

    async def _reconcile_once(self) -> None:
        async with self.session_factory() as db:
            servers = list((await db.scalars(select(Server).order_by(Server.id))).all())
        wanted = {
            server.id: server
            for server in servers
            if server.status not in {"delete_pending", "deleting", "uninstalled"}
        }

        for server_id, task in list(self._tasks.items()):
            if server_id not in wanted:
                task.cancel()
                self._tasks.pop(server_id, None)
                self._status.pop(server_id, None)

        for server_id, server in wanted.items():
            status = self._status.get(server_id)
            if status is None:
                status = TunnelStatus(server_id, server.name, server.host)
                self._status[server_id] = status
            else:
                status.name = server.name
                status.host = server.host
                if status.state == "stopped":
                    status.mark("pending")

            task = self._tasks.get(server_id)
            if task is None or task.done():
                if task is not None and task.done() and not task.cancelled():
                    exc = task.exception()
                    if exc is not None:
                        log.warning(
                            "tunnel_task_crashed",
                            extra={"data": {"server": server.name, "error": str(exc)[:200]}},
                        )
                self._tasks[server_id] = asyncio.create_task(
                    self._run_server(server_id), name=f"tunnel-{server.name}"
                )

    async def _load_server(self, server_id: int) -> Server | None:
        async with self.session_factory() as db:
            return await db.get(Server, server_id)

    def _credentials(self, server: Server) -> tuple[str | None, str | None]:
        if not server.secret_enc:
            return None, None
        raw = self.secret_box.decrypt(server.secret_enc)
        if server.auth_type == "key":
            return None, raw
        return raw, None

    async def _run_server(self, server_id: int) -> None:
        backoff = MIN_BACKOFF
        while not self._stopping:
            server = await self._load_server(server_id)
            if server is None:
                return
            status = self._status.get(server_id)
            if status is None:
                status = TunnelStatus(server_id, server.name, server.host)
                self._status[server_id] = status

            conn = None
            listener = None
            try:
                status.mark("connecting")
                password, private_key = self._credentials(server)
                conn = await self.connector(
                    host=server.host,
                    port=server.ssh_port,
                    username=server.ssh_user,
                    password=password,
                    private_key=private_key,
                    known_host_key=None,
                )
                await ssh.run(
                    conn,
                    CLEANUP_TEMPLATE.format(port=self.remote_port),
                    timeout=CONNECT_TIMEOUT,
                )
                listener = await conn.forward_remote_port(
                    "127.0.0.1", self.remote_port, "127.0.0.1", self.dest_port
                )
                if listener is None:
                    raise RuntimeError("remote port forwarding was refused")
                status.mark("up")
                backoff = MIN_BACKOFF
                log.info(
                    "tunnel_up",
                    extra={
                        "data": {
                            "server": server.name,
                            "host": server.host,
                            "listen": f"127.0.0.1:{self.remote_port}",
                        }
                    },
                )
                await conn.wait_closed()
                status.mark("retrying", "connection closed")
                log.warning("tunnel_closed", extra={"data": {"server": server.name}})
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - retried by the loop
                status.mark("retrying", str(exc))
                log.warning(
                    "tunnel_failed",
                    extra={"data": {"server": server.name, "error": str(exc)[:200]}},
                )
            finally:
                if listener is not None:
                    try:
                        listener.close()
                    except Exception:  # noqa: BLE001
                        pass
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001
                        pass

            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)
