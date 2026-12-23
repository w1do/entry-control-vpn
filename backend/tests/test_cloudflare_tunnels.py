from __future__ import annotations

import asyncio
import base64
import json

import pytest
from sqlalchemy import select

from app.api.errors import ApiError
from app.core.crypto import SecretBox
from app.core.db import create_all, dispose_engine, get_session_factory, init_engine
from app.models.ops import Job
from app.models.servers import Server
from app.models.tunnels import (
    CloudflareConnector,
    CloudflareServer,
    CloudflareSettings,
    CloudflareTunnel,
)
from app.services import cloudflare_tunnels as service
from app.services import ssh
from app.services.cloudflare import CloudflareError
from app.services.provisioning import execute_job
from tests.conftest import make_settings

ZONE_ID = "zone-1"
ZONE_NAME = "example.com"
ACCOUNT_ID = "acc"


class FakeConnection:
    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.commands: list[str] = []
        self.fail_remove = False
        self.fail_configure = False
        self.active = True
        self.closed = False

    async def run(self, command, input=None, check=False, timeout=None):  # noqa: A002, ANN001
        self.commands.append(command)
        if "command -v cloudflared" in command:
            return ssh.SSHResult(0, "/usr/local/bin/cloudflared\n", "")
        if command.startswith("cat "):
            path = command.split("cat ", 1)[1].split(" 2>/dev/null")[0].strip()
            return ssh.SSHResult(0, self.files.get(path, ""), "")
        if "systemctl is-active" in command:
            return ssh.SSHResult(0, "active\n" if self.active else "inactive\n", "")
        if "rm -f" in command:
            if "systemctl disable --now" in command:
                self.active = False
            if self.fail_remove:
                return ssh.SSHResult(0, "", "")
            for path in (
                "/etc/systemd/system/cloudflared.service",
                "/etc/cloudflared/config.yml",
                "/etc/cloudflared/credentials.json",
                "/etc/cloudflared/token.env",
            ):
                self.files.pop(path, None)
            return ssh.SSHResult(0, "", "")
        if "systemctl stop cloudflared" in command:
            self.active = False
            return ssh.SSHResult(0, "", "")
        if "systemctl restart cloudflared" in command or "systemctl enable --now" in command:
            self.active = True
            return ssh.SSHResult(0, "", "")
        if "test -f /etc/systemd/system/cloudflared.service" in command:
            present = "/etc/systemd/system/cloudflared.service" in self.files
            return ssh.SSHResult(0, "present\n" if present else "absent\n", "")
        if self.fail_configure and "systemctl" in command:
            return ssh.SSHResult(1, "", "systemctl failed")
        return ssh.SSHResult(0, "", "")

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


class FakeCloudflare:
    def __init__(self) -> None:
        self.tunnels: dict[str, dict] = {}
        self.dns: dict[str, dict] = {}
        self.configs: dict[str, list[dict]] = {}
        self.tokens: dict[str, str] = {}
        self.deleted_tunnels: list[str] = []
        self.dropped_connections: list[str] = []
        self.fail_create_tunnel = False
        self.fail_create_dns = False
        self.fail_delete_dns = False
        self.fail_delete_tunnel = False
        self.connections = 1
        self.tunnel_status = "healthy"
        self._counter = 0

    async def verify_token(self) -> None:
        return None

    async def list_zones(self) -> list[dict]:
        return [{"id": ZONE_ID, "name": ZONE_NAME, "account": {"id": ACCOUNT_ID}}]

    async def get_zone(self, zone_id: str) -> dict:
        return {"id": zone_id, "name": ZONE_NAME, "account": {"id": ACCOUNT_ID}}

    async def create_tunnel(
        self, account_id: str, name: str, *, config_src: str = "cloudflare"
    ) -> dict:
        if self.fail_create_tunnel:
            raise CloudflareError("tunnel create failed")
        self._counter += 1
        tunnel_id = f"tunnel-{self._counter}"
        raw = json.dumps({"a": account_id, "t": tunnel_id, "s": "secret"}).encode()
        token = base64.b64encode(raw).decode()
        self.tunnels[tunnel_id] = {
            "id": tunnel_id,
            "name": name,
            "config_src": config_src,
        }
        self.tokens[tunnel_id] = token
        return {"id": tunnel_id, "name": name, "config_src": config_src}

    async def get_tunnel_token(self, account_id: str, tunnel_id: str) -> str:
        if tunnel_id not in self.tunnels:
            raise CloudflareError("tunnel token failed")
        return self.tokens[tunnel_id]

    async def get_tunnel_config(self, account_id: str, tunnel_id: str) -> list[dict]:
        return list(self.configs.get(tunnel_id, []))

    async def put_tunnel_config(
        self, account_id: str, tunnel_id: str, ingress: list[dict]
    ) -> None:
        if tunnel_id not in self.tunnels:
            raise CloudflareError("tunnel config failed")
        self.configs[tunnel_id] = list(ingress)

    async def delete_tunnel_connections(self, account_id: str, tunnel_id: str) -> None:
        self.dropped_connections.append(tunnel_id)

    async def delete_tunnel(self, account_id: str, tunnel_id: str) -> None:
        if self.fail_delete_tunnel:
            raise CloudflareError("tunnel delete failed")
        self.deleted_tunnels.append(tunnel_id)
        self.tunnels.pop(tunnel_id, None)
        self.configs.pop(tunnel_id, None)

    async def get_tunnel(self, account_id: str, tunnel_id: str) -> dict:
        connections = [{"id": f"conn-{index}"} for index in range(self.connections)]
        return {
            "id": tunnel_id,
            "status": self.tunnel_status,
            "connections": connections,
        }

    async def find_dns_record(self, zone_id: str, hostname: str) -> dict | None:
        return self.dns.get(hostname)

    async def create_dns_record(self, zone_id: str, hostname: str, tunnel_id: str) -> dict:
        if self.fail_create_dns:
            raise CloudflareError("dns create failed")
        record = {"id": f"dns-{len(self.dns) + 1}", "name": hostname}
        self.dns[hostname] = record
        return record

    async def delete_dns_record(self, zone_id: str, record_id: str) -> None:
        if self.fail_delete_dns:
            raise CloudflareError("dns delete failed")
        for hostname, record in list(self.dns.items()):
            if record["id"] == record_id:
                del self.dns[hostname]


@pytest.fixture(autouse=True)
def _cleanup_engine():
    asyncio.run(dispose_engine())
    yield
    asyncio.run(dispose_engine())


@pytest.fixture(autouse=True)
def _probe_origin_ok(monkeypatch):
    """Без сети: публичный адрес по умолчанию отвечает 200, тесты переопределяют."""

    async def ok(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 200, ""

    monkeypatch.setattr(service, "probe_origin", ok)
    return ok


def _prepare(tmp_path) -> tuple[object, SecretBox, int]:
    settings = make_settings(tmp_path)
    box = SecretBox(settings.encryption_key)

    async def run() -> int:
        init_engine(settings)
        await create_all()
        async with get_session_factory()() as db:
            server = Server(
                name="node-1",
                host="203.0.113.10",
                ssh_user="root",
                auth_type="password",
                secret_enc=box.encrypt("ssh-password"),
                roles="entry",
                status="online",
            )
            db.add(server)
            await db.flush()
            db.add(
                CloudflareSettings(
                    id=1,
                    api_token_enc=box.encrypt("cf-token-abcd"),
                    api_token_last4="abcd",
                    zone_id=ZONE_ID,
                    zone_name=ZONE_NAME,
                    account_id=ACCOUNT_ID,
                    token_valid=True,
                )
            )
            await db.commit()
            return server.id

    return settings, box, asyncio.run(run())


def _patch_ssh(monkeypatch, conn: FakeConnection) -> None:
    async def fake_run(c, command, *, sudo=False, input_data=None, timeout=120):
        return await c.run(command)

    async def fake_put_text(c, path, content, *, mode=0o600, sudo=False, timeout=60):
        c.files[path] = content

    async def fake_connect(**kwargs):
        return conn

    monkeypatch.setattr(ssh, "run", fake_run)
    monkeypatch.setattr(ssh, "put_text", fake_put_text)
    monkeypatch.setattr(ssh, "connect", fake_connect)


def _patch_cloudflare(monkeypatch, fake: FakeCloudflare) -> None:
    monkeypatch.setattr(service, "make_client", lambda token: fake)


def _new_tunnel(
    settings,
    box,
    server_id: int | None,
    *,
    name: str = "Ассистент",
    port: int = 8000,
    origin_url: str | None = None,
) -> tuple[int, int]:
    payload: dict = {"name": name, "server_id": server_id, "port": port}
    if origin_url is not None:
        payload["origin_url"] = origin_url

    async def run() -> tuple[int, int]:
        async with get_session_factory()() as db:
            tunnel, job = await service.create_tunnel(db, box, payload)
            return tunnel.id, job.id

    return asyncio.run(run())


def _run_job(settings, box, job_id: int) -> None:
    asyncio.run(execute_job(job_id, settings, box, get_session_factory()))


def _fetch(tunnel_id: int) -> tuple[CloudflareTunnel | None, Job]:
    async def run() -> tuple[CloudflareTunnel | None, Job]:
        async with get_session_factory()() as db:
            tunnel = await db.get(CloudflareTunnel, tunnel_id)
            job = await db.scalar(select(Job).order_by(Job.id.desc()).limit(1))
            assert job is not None
            if tunnel is not None:
                db.expunge(tunnel)
            db.expunge(job)
            return tunnel, job

    return asyncio.run(run())


def test_settings_are_encrypted_and_masked(tmp_path, monkeypatch) -> None:
    settings, box, _ = _prepare(tmp_path)
    fake = FakeCloudflare()
    _patch_cloudflare(monkeypatch, fake)

    async def run() -> dict:
        async with get_session_factory()() as db:
            return await service.save_settings(db, box, {"api_token": "cf-token-abcd"})

    result = asyncio.run(run())
    assert result["configured"] is True
    assert result["api_token_masked"] == "****abcd"
    assert "cf-token-abcd" not in json.dumps(result)
    assert result["zone_name"] == ZONE_NAME
    assert result["token_valid"] is True

    async def stored() -> CloudflareSettings:
        async with get_session_factory()() as db:
            row = await db.get(CloudflareSettings, 1)
            assert row is not None
            return row

    row = asyncio.run(stored())
    assert row.api_token_enc != "cf-token-abcd"
    assert box.decrypt(row.api_token_enc or "") == "cf-token-abcd"


def test_settings_reject_invalid_token(tmp_path, monkeypatch) -> None:
    _, box, _ = _prepare(tmp_path)
    fake = FakeCloudflare()

    async def fail() -> None:
        raise CloudflareError("invalid token")

    fake.verify_token = fail  # type: ignore[method-assign]
    _patch_cloudflare(monkeypatch, fake)

    async def run() -> None:
        async with get_session_factory()() as db:
            with pytest.raises(ApiError) as excinfo:
                await service.save_settings(db, box, {"api_token": "bad"})
            assert excinfo.value.code == "cloudflare_token_invalid"

    asyncio.run(run())


def test_listening_ports_filter_system_services(tmp_path, monkeypatch) -> None:
    _, box, server_id = _prepare(tmp_path)
    conn = FakeConnection()

    async def run(command, input=None, check=False, timeout=None):  # noqa: A002, ANN001
        conn.commands.append(command)
        output = (
            "State Recv-Q Send-Q Local Address:Port Peer Address:Port Process\n"
            "LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:((\"sshd\",pid=1,fd=3))\n"
            "LISTEN 0 128 127.0.0.53:53 0.0.0.0:* users:((\"systemd-resolve\",pid=2,fd=3))\n"
            "LISTEN 0 128 127.0.0.1:8000 0.0.0.0:* users:((\"python3\",pid=3,fd=3))\n"
            "LISTEN 0 128 0.0.0.0:3000 0.0.0.0:* users:((\"node\",pid=4,fd=3))\n"
        )
        return ssh.SSHResult(0, output, "")

    conn.run = run  # type: ignore[method-assign]
    _patch_ssh(monkeypatch, conn)

    async def call() -> dict:
        async with get_session_factory()() as db:
            return await service.discover_ports(db, box, server_id)

    result = asyncio.run(call())
    assert [item["port"] for item in result["ports"]] == [3000, 8000]
    assert result["ports"][0]["process"] == "node"
    assert result["filtered"] == 2
    assert result["warnings"] == []


def test_create_tunnel_job_success(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id)
    _run_job(settings, box, job_id)

    tunnel, job = _fetch(tunnel_id)
    assert job.status == "succeeded", job.error
    assert tunnel is not None
    assert tunnel.status == "active"
    assert tunnel.hostname == f"assistent.{ZONE_NAME}"
    assert tunnel.cf_dns_record_id
    assert tunnel.connections == 1
    assert list(fake.tunnels) == ["tunnel-1"]
    assert fake.tunnels["tunnel-1"]["config_src"] == "cloudflare"
    assert f"assistent.{ZONE_NAME}" in fake.dns

    # Remotely-managed: the ingress lives in Cloudflare, the node only has the
    # connector token and a unit that runs cloudflared by token.
    assert fake.configs["tunnel-1"] == [
        {"hostname": f"assistent.{ZONE_NAME}", "service": "http://127.0.0.1:8000"},
        {"service": "http_status:404"},
    ]
    token_env = conn.files["/etc/cloudflared/token.env"]
    assert token_env == f"TUNNEL_TOKEN={fake.tokens['tunnel-1']}\n"
    assert "/etc/cloudflared/config.yml" not in conn.files
    assert "/etc/cloudflared/credentials.json" not in conn.files
    unit = conn.files["/etc/systemd/system/cloudflared.service"]
    assert "EnvironmentFile=/etc/cloudflared/token.env" in unit
    assert "cloudflared tunnel --no-autoupdate run" in unit
    assert any("systemctl restart cloudflared.service" in command for command in conn.commands)

    async def connectors() -> list:
        async with get_session_factory()() as db:
            return list((await db.scalars(select(CloudflareConnector))).all())

    rows = asyncio.run(connectors())
    assert [(row.server_id, row.status) for row in rows] == [(1, "active")]


def test_create_tunnel_rejects_duplicate_name_and_reserved_port(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    _patch_cloudflare(monkeypatch, FakeCloudflare())

    async def run() -> None:
        async with get_session_factory()() as db:
            await service.create_tunnel(db, box, {"name": "Ассистент", "server_id": server_id, "port": 8000})
            with pytest.raises(ApiError) as duplicate:
                await service.create_tunnel(
                    db, box, {"name": "ассистент", "server_id": server_id, "port": 8001}
                )
            assert duplicate.value.code == "tunnel_name_taken"
            with pytest.raises(ApiError) as reserved:
                await service.create_tunnel(
                    db, box, {"name": "Another", "server_id": server_id, "port": 22}
                )
            assert reserved.value.code == "port_reserved"

    asyncio.run(run())


def test_create_tunnel_rolls_back_on_cloudflare_error(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    fake.fail_create_dns = True
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id)
    _run_job(settings, box, job_id)

    tunnel, job = _fetch(tunnel_id)
    assert job.status == "failed"
    assert "dns create failed" in (job.error or "")
    assert tunnel is None
    assert fake.dns == {}
    assert conn.files.get("/etc/systemd/system/cloudflared.service") is None
    # the Cloudflare tunnel created before the failure is removed again
    assert fake.deleted_tunnels == ["tunnel-1"]
    assert "tunnel-1" in fake.dropped_connections

    async def no_rows() -> tuple[list, list]:
        async with get_session_factory()() as db:
            services = list((await db.scalars(select(CloudflareServer))).all())
            connectors = list((await db.scalars(select(CloudflareConnector))).all())
            return services, connectors

    assert asyncio.run(no_rows()) == ([], [])


def _create_two(settings, box, server_id) -> tuple[int, int]:
    first_id, first_job = _new_tunnel(settings, box, server_id, name="Первый", port=8000)
    _run_job(settings, box, first_job)
    second_id, second_job = _new_tunnel(settings, box, server_id, name="Второй", port=8001)
    _run_job(settings, box, second_job)
    return first_id, second_id


def _delete(settings, box, tunnel_id: int, name: str) -> int:
    async def run() -> int:
        async with get_session_factory()() as db:
            _, job = await service.request_delete(db, tunnel_id, {"confirm_name": name})
            return job.id

    return asyncio.run(run())


def test_delete_last_tunnel_removes_service_and_cloudflare_tunnel(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Первый")
    _run_job(settings, box, job_id)
    delete_job = _delete(settings, box, tunnel_id, "Первый")
    _run_job(settings, box, delete_job)

    tunnel, job = _fetch(tunnel_id)
    assert job.status == "succeeded", job.error
    assert tunnel is None
    assert fake.deleted_tunnels == ["tunnel-1"]
    assert "tunnel-1" in fake.dropped_connections
    assert fake.dns == {}
    assert fake.configs == {}
    assert conn.files.get("/etc/systemd/system/cloudflared.service") is None
    assert conn.files.get("/etc/cloudflared/token.env") is None

    async def rows() -> tuple[list, list]:
        async with get_session_factory()() as db:
            services = list((await db.scalars(select(CloudflareServer))).all())
            connectors = list((await db.scalars(select(CloudflareConnector))).all())
            return services, connectors

    assert asyncio.run(rows()) == ([], [])


def test_delete_one_of_two_tunnels_keeps_service(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    first_id, second_id = _create_two(settings, box, server_id)
    delete_job = _delete(settings, box, first_id, "Первый")
    _run_job(settings, box, delete_job)

    first, job = _fetch(first_id)
    assert job.status == "succeeded", job.error
    assert first is None
    assert fake.deleted_tunnels == []
    assert "/etc/systemd/system/cloudflared.service" in conn.files
    ingress = fake.configs["tunnel-1"]
    assert {"hostname": "vtoroy.example.com", "service": "http://127.0.0.1:8001"} in ingress
    assert all(rule.get("hostname") != "pervyy.example.com" for rule in ingress)

    second, _ = _fetch(second_id)
    assert second is not None and second.status == "active"


def test_partial_cleanup_can_be_retried(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    conn.fail_remove = True
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Первый")
    _run_job(settings, box, job_id)
    delete_job = _delete(settings, box, tunnel_id, "Первый")
    _run_job(settings, box, delete_job)

    tunnel, job = _fetch(tunnel_id)
    assert job.status == "failed"
    assert tunnel is not None
    assert tunnel.status == "cleanup_required"
    assert tunnel.error

    conn.fail_remove = False

    async def retry() -> int:
        async with get_session_factory()() as db:
            _, retry_job = await service.request_cleanup(db, tunnel_id)
            return retry_job.id

    retry_job_id = asyncio.run(retry())
    _run_job(settings, box, retry_job_id)
    tunnel, job = _fetch(tunnel_id)
    assert job.status == "succeeded", job.error
    assert tunnel is None
    assert conn.files.get("/etc/systemd/system/cloudflared.service") is None


def _action(box, tunnel_id: int, action: str) -> CloudflareTunnel:
    async def run() -> CloudflareTunnel:
        async with get_session_factory()() as db:
            tunnel = await service.apply_action(db, box, tunnel_id, action)
            return tunnel

    return asyncio.run(run())


def test_pause_resume_and_stop(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Первый")
    _run_job(settings, box, job_id)

    tunnel = _action(box, tunnel_id, "pause")
    assert tunnel.status == "paused"
    paused = fake.configs["tunnel-1"]
    assert paused == [{"service": "http_status:404"}]

    tunnel = _action(box, tunnel_id, "resume")
    assert tunnel.status == "active"
    resumed = fake.configs["tunnel-1"]
    assert {"hostname": "pervyy.example.com", "service": "http://127.0.0.1:8000"} in resumed

    tunnel = _action(box, tunnel_id, "stop")
    assert tunnel.status == "stopped"
    assert any("systemctl stop cloudflared.service" in command for command in conn.commands)

    tunnel = _action(box, tunnel_id, "resume")
    assert tunnel.status == "active"
    assert any("systemctl restart cloudflared.service" in command for command in conn.commands)


def test_action_keeps_status_when_ssh_is_unavailable(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Первый")
    _run_job(settings, box, job_id)

    async def fail(**kwargs):
        raise ssh.SSHConnectionError("host_unreachable", "SSH недоступен")

    monkeypatch.setattr(ssh, "connect", fail)

    # pause/resume remotely-managed tunnels only change Cloudflare, so the SSH
    # failure shows up on ``stop``, which reaches the node.
    async def run() -> None:
        async with get_session_factory()() as db:
            with pytest.raises(ApiError) as excinfo:
                await service.apply_action(db, box, tunnel_id, "stop")
            assert excinfo.value.code == "host_unreachable"
            await db.rollback()

    asyncio.run(run())
    tunnel, _ = _fetch(tunnel_id)
    assert tunnel is not None and tunnel.status == "active"


def test_operations_journal_lists_steps(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Первый")
    _run_job(settings, box, job_id)

    async def run() -> list[dict]:
        async with get_session_factory()() as db:
            return await service.list_operations(db, tunnel_id)

    operations = asyncio.run(run())
    assert len(operations) == 1
    assert operations[0]["action"] == "create"
    assert operations[0]["status"] == "succeeded"
    assert operations[0]["duration_ms"] is not None
    steps = [step["step"] for step in operations[0]["steps"]]
    assert "ssh_connect" in steps
    assert "active" in steps


def test_cleanup_required_when_cloudflare_delete_fails(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Первый")
    _run_job(settings, box, job_id)
    fake.fail_delete_dns = True
    delete_job = _delete(settings, box, tunnel_id, "Первый")
    _run_job(settings, box, delete_job)

    tunnel, job = _fetch(tunnel_id)
    assert job.status == "failed"
    assert tunnel is not None and tunnel.status == "cleanup_required"
    assert "dns delete failed" in (tunnel.error or "")
    assert f"pervyy.{ZONE_NAME}" in fake.dns

    fake.fail_delete_dns = False

    async def retry() -> int:
        async with get_session_factory()() as db:
            _, retry_job = await service.request_cleanup(db, tunnel_id)
            return retry_job.id

    _run_job(settings, box, asyncio.run(retry()))
    tunnel, job = _fetch(tunnel_id)
    assert job.status == "succeeded", job.error
    assert tunnel is None
    assert fake.dns == {}


def _steps(tunnel_id: int) -> list[str]:
    async def run() -> list[str]:
        async with get_session_factory()() as db:
            operations = await service.list_operations(db, tunnel_id)
        return [step["step"] or "" for step in operations[0]["steps"]]

    return asyncio.run(run())


def test_create_tunnel_marks_degraded_when_origin_returns_502(
    tmp_path, monkeypatch
) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    async def bad_gateway(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 502, "HTTP 502"

    monkeypatch.setattr(service, "probe_origin", bad_gateway)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, port=8000)
    _run_job(settings, box, job_id)

    tunnel, job = _fetch(tunnel_id)
    assert job.status == "succeeded", job.error
    assert tunnel is not None
    assert tunnel.status == "degraded"
    assert "HTTP 502" in (tunnel.error or "")
    assert "127.0.0.1:8000" in (tunnel.error or "")
    assert "degraded" in _steps(tunnel_id)
    assert tunnel.hostname == f"assistent.{ZONE_NAME}"


def test_create_tunnel_warns_without_connector(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    fake.connections = 0
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)
    monkeypatch.setattr(service, "CONNECTOR_WAIT_SECONDS", 0.0)

    probed: list[str] = []

    async def traced(hostname, **kwargs):  # noqa: ANN001
        probed.append(hostname)
        return 200, ""

    monkeypatch.setattr(service, "probe_origin", traced)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, port=8000)
    _run_job(settings, box, job_id)

    tunnel, job = _fetch(tunnel_id)
    assert job.status == "succeeded", job.error
    assert tunnel is not None
    assert tunnel.status == "degraded"
    assert "cloudflared не подключён" in (tunnel.error or "")
    assert probed == []


def test_check_tunnel_switches_between_active_and_degraded(
    tmp_path, monkeypatch
) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, port=8000)
    _run_job(settings, box, job_id)
    assert _fetch(tunnel_id)[0].status == "active"

    async def check() -> tuple[str, str | None]:
        async with get_session_factory()() as db:
            tunnel = await service.check_tunnel(db, box, tunnel_id)
            return tunnel.status, tunnel.error

    async def bad_gateway(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 530, "HTTP 530"

    monkeypatch.setattr(service, "probe_origin", bad_gateway)
    assert asyncio.run(check()) == (
        "degraded",
        "Origin не отвечает на порту 8000 узла: HTTP 530. Запустите приложение на 127.0.0.1:8000",
    )

    async def ok(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 404, ""

    monkeypatch.setattr(service, "probe_origin", ok)
    assert asyncio.run(check()) == ("active", None)


def test_check_tunnel_rejects_other_statuses(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, FakeCloudflare())

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Первый")
    _run_job(settings, box, job_id)
    _action(box, tunnel_id, "pause")

    async def run() -> None:
        async with get_session_factory()() as db:
            with pytest.raises(ApiError) as excinfo:
                await service.check_tunnel(db, box, tunnel_id)
            assert excinfo.value.code == "invalid_state"

    asyncio.run(run())
    assert _fetch(tunnel_id)[0].status == "paused"


def test_refresh_tunnels_updates_status_and_survives_missing_token(
    tmp_path, monkeypatch
) -> None:
    settings, box, server_id = _prepare(tmp_path)
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, FakeCloudflare())

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, port=8000)
    _run_job(settings, box, job_id)

    async def refresh() -> dict[str, int]:
        async with get_session_factory()() as db:
            return await service.refresh_tunnel_statuses(db, box)

    assert asyncio.run(refresh()) == {
        "checked": 1,
        "active": 1,
        "degraded": 0,
        "awaiting_connector": 0,
        "skipped": 0,
    }

    async def bad_gateway(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 502, "HTTP 502"

    monkeypatch.setattr(service, "probe_origin", bad_gateway)
    assert asyncio.run(refresh()) == {
        "checked": 1,
        "active": 0,
        "degraded": 1,
        "awaiting_connector": 0,
        "skipped": 0,
    }
    assert _fetch(tunnel_id)[0].status == "degraded"

    async def forget_token() -> None:
        async with get_session_factory()() as db:
            row = await db.get(CloudflareSettings, 1)
            assert row is not None
            row.api_token_enc = None
            await db.commit()

    asyncio.run(forget_token())
    assert asyncio.run(refresh()) == {
        "checked": 0,
        "active": 0,
        "degraded": 0,
        "awaiting_connector": 0,
        "skipped": 1,
    }
    assert _fetch(tunnel_id)[0].status == "degraded"


def test_probe_port_reports_whether_application_answers(
    tmp_path, monkeypatch
) -> None:
    _, box, server_id = _prepare(tmp_path)
    conn = FakeConnection()

    async def answering(command, input=None, check=False, timeout=None):  # noqa: A002, ANN001
        conn.commands.append(command)
        return ssh.SSHResult(0, "200", "")

    conn.run = answering  # type: ignore[method-assign]
    _patch_ssh(monkeypatch, conn)

    async def call(port: int) -> dict:
        async with get_session_factory()() as db:
            return await service.probe_port(db, box, {"server_id": server_id, "port": port})

    up = asyncio.run(call(8000))
    assert up["http_code"] == 200
    assert up["reachable"] is True
    assert up["warnings"] == []
    assert any("127.0.0.1:8000/" in command for command in conn.commands)

    async def refusing(command, input=None, check=False, timeout=None):  # noqa: A002, ANN001
        conn.commands.append(command)
        return ssh.SSHResult(7, "000", "curl: (7) Failed to connect")

    conn.run = refusing  # type: ignore[method-assign]
    down = asyncio.run(call(8001))
    assert down["http_code"] == 0
    assert down["reachable"] is False
    assert down["warnings"] == [
        "Порт 8001 не отвечает по HTTP — адрес вернёт 502, пока приложение не запущено"
    ]


def test_create_second_tunnel_keeps_degraded_ingress(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    async def bad_gateway(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 502, "HTTP 502"

    monkeypatch.setattr(service, "probe_origin", bad_gateway)
    first_id, first_job = _new_tunnel(settings, box, server_id, name="Первый", port=8000)
    _run_job(settings, box, first_job)
    assert _fetch(first_id)[0].status == "degraded"

    async def origin_answers(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 200, ""

    monkeypatch.setattr(service, "probe_origin", origin_answers)
    second_id, second_job = _new_tunnel(settings, box, server_id, name="Второй", port=8001)
    _run_job(settings, box, second_job)

    assert _fetch(second_id)[0].status == "active"
    ingress = fake.configs["tunnel-1"]
    hostnames = [rule.get("hostname") for rule in ingress]
    assert f"pervyy.{ZONE_NAME}" in hostnames
    assert f"vtoroy.{ZONE_NAME}" in hostnames
    assert ingress[-1] == {"service": "http_status:404"}


def _add_server(box: SecretBox, *, name: str, host: str) -> int:
    async def run() -> int:
        async with get_session_factory()() as db:
            server = Server(
                name=name,
                host=host,
                ssh_user="root",
                auth_type="password",
                secret_enc=box.encrypt("ssh-password"),
                roles="exit",
                status="online",
            )
            db.add(server)
            await db.commit()
            return server.id

    return asyncio.run(run())


def _patch_ssh_multi(monkeypatch, connections: dict[str, FakeConnection]) -> None:
    """One fake SSH connection per host, so extra connectors are traceable."""

    async def fake_run(c, command, *, sudo=False, input_data=None, timeout=120):
        return await c.run(command)

    async def fake_put_text(c, path, content, *, mode=0o600, sudo=False, timeout=60):
        c.files[path] = content

    async def fake_connect(**kwargs):
        return connections[kwargs["host"]]

    monkeypatch.setattr(ssh, "run", fake_run)
    monkeypatch.setattr(ssh, "put_text", fake_put_text)
    monkeypatch.setattr(ssh, "connect", fake_connect)


def _seed_local_tunnel(settings, box, server_id: int) -> int:
    """A row created by the first release: config.yml and credentials.json on the node."""

    async def run() -> int:
        async with get_session_factory()() as db:
            raw = json.dumps({"a": ACCOUNT_ID, "t": "tunnel-local", "s": "secret"}).encode()
            token = base64.b64encode(raw).decode()
            service_row = CloudflareServer(
                server_id=server_id,
                cf_tunnel_id="tunnel-local",
                tunnel_name="panel-node-1",
                account_id=ACCOUNT_ID,
                token_enc=box.encrypt(token),
                config_src="local",
            )
            db.add(service_row)
            await db.flush()
            tunnel = CloudflareTunnel(
                server_id=server_id,
                cloudflare_server_id=service_row.id,
                name="Старый",
                slug="staryy",
                hostname="staryy.example.com",
                port=8000,
                status="active",
                zone_id=ZONE_ID,
                cf_dns_record_id="dns-local",
            )
            db.add(tunnel)
            await db.commit()
            return tunnel.id

    return asyncio.run(run())


def test_create_external_tunnel_waits_for_connector(tmp_path, monkeypatch) -> None:
    settings, box, _ = _prepare(tmp_path)
    fake = FakeCloudflare()
    fake.connections = 0
    _patch_cloudflare(monkeypatch, fake)

    async def no_ssh(**kwargs):  # noqa: ANN001, ARG001
        raise AssertionError("внешний туннель не может ходить по SSH")

    monkeypatch.setattr(ssh, "connect", no_ssh)

    tunnel_id, job_id = _new_tunnel(settings, box, None, name="Ноутбук", port=8080)
    _run_job(settings, box, job_id)

    tunnel, job = _fetch(tunnel_id)
    assert job.status == "succeeded", job.error
    assert tunnel is not None
    assert tunnel.server_id is None
    assert tunnel.status == "awaiting_connector"
    assert tunnel.error is None
    assert tunnel.connections == 0
    assert fake.tunnels["tunnel-1"]["name"] == "panel-ext-noutbuk"
    assert fake.tunnels["tunnel-1"]["config_src"] == "cloudflare"
    assert fake.configs["tunnel-1"] == [
        {"hostname": f"noutbuk.{ZONE_NAME}", "service": "http://127.0.0.1:8080"},
        {"service": "http_status:404"},
    ]
    assert "awaiting_connector" in _steps(tunnel_id)

    async def rows() -> tuple[list, list]:
        async with get_session_factory()() as db:
            services = list((await db.scalars(select(CloudflareServer))).all())
            connectors = list((await db.scalars(select(CloudflareConnector))).all())
            return services, connectors

    services, connectors = asyncio.run(rows())
    assert [row.server_id for row in services] == [None]
    assert connectors == []

    async def view() -> dict:
        async with get_session_factory()() as db:
            row = await db.get(CloudflareTunnel, tunnel_id)
            return await service.tunnel_view(db, row)

    payload = asyncio.run(view())
    assert payload["kind"] == "external"
    assert payload["server_id"] is None and payload["server_name"] is None
    assert payload["config_src"] == "cloudflare"
    assert payload["origin_url"] == "http://127.0.0.1:8080"
    assert payload["connectors"] == []
    assert payload["connections"] == 0


def test_external_tunnel_becomes_active_after_connector(tmp_path, monkeypatch) -> None:
    settings, box, _ = _prepare(tmp_path)
    fake = FakeCloudflare()
    fake.connections = 0
    _patch_cloudflare(monkeypatch, fake)

    async def no_ssh(**kwargs):  # noqa: ANN001, ARG001
        raise AssertionError("внешний туннель не может ходить по SSH")

    monkeypatch.setattr(ssh, "connect", no_ssh)
    tunnel_id, job_id = _new_tunnel(settings, box, None, name="Ноутбук", port=8080)
    _run_job(settings, box, job_id)
    assert _fetch(tunnel_id)[0].status == "awaiting_connector"

    async def refresh() -> dict[str, int]:
        async with get_session_factory()() as db:
            return await service.refresh_tunnel_statuses(db, box)

    assert asyncio.run(refresh()) == {
        "checked": 1,
        "active": 0,
        "degraded": 0,
        "awaiting_connector": 1,
        "skipped": 0,
    }

    fake.connections = 2
    assert asyncio.run(refresh()) == {
        "checked": 1,
        "active": 1,
        "degraded": 0,
        "awaiting_connector": 0,
        "skipped": 0,
    }
    tunnel = _fetch(tunnel_id)[0]
    assert tunnel is not None and tunnel.status == "active"
    assert tunnel.connections == 2
    assert tunnel.error is None

    async def bad_gateway(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 502, "HTTP 502"

    monkeypatch.setattr(service, "probe_origin", bad_gateway)
    assert asyncio.run(refresh())["degraded"] == 1
    tunnel = _fetch(tunnel_id)[0]
    assert tunnel is not None
    assert tunnel.status == "degraded"
    assert "Origin http://127.0.0.1:8080 не отвечает: HTTP 502" in (tunnel.error or "")


def test_external_tunnel_accepts_origin_url(tmp_path, monkeypatch) -> None:
    settings, box, _ = _prepare(tmp_path)
    fake = FakeCloudflare()
    fake.connections = 0
    _patch_cloudflare(monkeypatch, fake)

    async def no_ssh(**kwargs):  # noqa: ANN001, ARG001
        raise AssertionError("внешний туннель не может ходить по SSH")

    monkeypatch.setattr(ssh, "connect", no_ssh)
    tunnel_id, job_id = _new_tunnel(
        settings, box, None, name="Ассистент", port=8088, origin_url="http://127.0.0.1:8088/"
    )
    _run_job(settings, box, job_id)
    assert fake.configs["tunnel-1"] == [
        {"hostname": f"assistent.{ZONE_NAME}", "service": "http://127.0.0.1:8088"},
        {"service": "http_status:404"},
    ]
    tunnel = _fetch(tunnel_id)[0]
    assert tunnel is not None and tunnel.origin_url == "http://127.0.0.1:8088"

    async def bad_origin() -> None:
        async with get_session_factory()() as db:
            with pytest.raises(ApiError) as excinfo:
                await service.create_tunnel(
                    db,
                    box,
                    {"name": "Плохой", "server_id": None, "port": 8088, "origin_url": "ftp://x"},
                )
            assert excinfo.value.code == "invalid_origin_url"

    asyncio.run(bad_origin())


def test_connector_command_returns_token_and_commands(
    tmp_path, monkeypatch, caplog
) -> None:
    caplog.set_level("DEBUG")
    settings, box, _ = _prepare(tmp_path)
    fake = FakeCloudflare()
    fake.connections = 0
    _patch_cloudflare(monkeypatch, fake)

    async def no_ssh(**kwargs):  # noqa: ANN001, ARG001
        raise AssertionError("внешний туннель не может ходить по SSH")

    monkeypatch.setattr(ssh, "connect", no_ssh)
    tunnel_id, job_id = _new_tunnel(settings, box, None, name="Ноутбук", port=8088)
    _run_job(settings, box, job_id)
    token = fake.tokens["tunnel-1"]

    async def call() -> dict:
        async with get_session_factory()() as db:
            return await service.connector_command(db, box, tunnel_id)

    payload = asyncio.run(call())
    assert payload["token"] == token
    assert payload["origin_url"] == "http://127.0.0.1:8088"
    assert payload["hostname"] == f"noutbuk.{ZONE_NAME}"
    commands = payload["commands"]
    assert set(commands) == {"docker", "docker_compose", "linux_systemd", "windows", "macos"}
    assert commands["docker"].startswith("docker run -d --name cloudflared-")
    assert "--network host cloudflare/cloudflared:latest tunnel --no-autoupdate run" in commands[
        "docker"
    ]
    assert commands["linux_systemd"].endswith(f"cloudflared service install {token}")
    assert commands["windows"] == f"cloudflared.exe service install {token}"
    assert token in commands["macos"]
    assert "host.docker.internal:8088" in " ".join(payload["notes"])

    # the token is not stored in the job journal
    async def journal() -> str:
        async with get_session_factory()() as db:
            return json.dumps(await service.list_operations(db, tunnel_id), ensure_ascii=False)

    assert token not in asyncio.run(journal())
    assert token not in caplog.text


def test_connector_command_rejects_locally_managed_tunnel(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    _patch_cloudflare(monkeypatch, FakeCloudflare())
    tunnel_id = _seed_local_tunnel(settings, box, server_id)

    async def call() -> None:
        async with get_session_factory()() as db:
            with pytest.raises(ApiError) as excinfo:
                await service.connector_command(db, box, tunnel_id)
            assert excinfo.value.code == "connector_not_supported"
            assert "пересоздайте" in excinfo.value.message.lower()

    asyncio.run(call())


def test_legacy_local_tunnel_keeps_config_yml(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)
    tunnel_id = _seed_local_tunnel(settings, box, server_id)

    tunnel = _action(box, tunnel_id, "pause")
    assert tunnel.status == "paused"
    config = conn.files["/etc/cloudflared/config.yml"]
    assert "tunnel: tunnel-local" in config
    assert "hostname: staryy.example.com" not in config
    assert "service: http_status:404" in config
    assert json.loads(conn.files["/etc/cloudflared/credentials.json"])["TunnelID"] == "tunnel-local"

    tunnel = _action(box, tunnel_id, "resume")
    assert tunnel.status == "active"
    assert "hostname: staryy.example.com" in conn.files["/etc/cloudflared/config.yml"]
    assert fake.configs == {}

    delete_job = _delete(settings, box, tunnel_id, "Старый")
    _run_job(settings, box, delete_job)
    assert _fetch(tunnel_id)[0] is None
    assert fake.deleted_tunnels == ["tunnel-local"]
    assert fake.dns == {}
    assert conn.files.get("/etc/systemd/system/cloudflared.service") is None


def test_extra_connector_add_and_remove(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    second_id = _add_server(box, name="node-2", host="203.0.113.20")
    fake = FakeCloudflare()
    first_conn = FakeConnection()
    second_conn = FakeConnection()
    _patch_ssh_multi(
        monkeypatch,
        {"203.0.113.10": first_conn, "203.0.113.20": second_conn},
    )
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Ассистент", port=8000)
    _run_job(settings, box, job_id)

    async def add() -> int:
        async with get_session_factory()() as db:
            _, job = await service.add_connector(db, tunnel_id, {"server_id": second_id})
            return job.id

    add_job = asyncio.run(add())
    _run_job(settings, box, add_job)

    async def connectors() -> list[dict]:
        async with get_session_factory()() as db:
            return await service.list_connectors(db, tunnel_id)

    listed = asyncio.run(connectors())["connectors"]
    assert [(row["server_id"], row["server_name"], row["status"]) for row in listed] == [
        (server_id, "node-1", "active"),
        (second_id, "node-2", "active"),
    ]
    assert f"TUNNEL_TOKEN={fake.tokens['tunnel-1']}" in second_conn.files[
        "/etc/cloudflared/token.env"
    ]
    assert "/etc/cloudflared/config.yml" not in second_conn.files

    async def remove() -> int:
        async with get_session_factory()() as db:
            _, job = await service.remove_connector(db, tunnel_id, second_id)
            return job.id

    remove_job = asyncio.run(remove())
    _run_job(settings, box, remove_job)
    assert [row["server_id"] for row in asyncio.run(connectors())["connectors"]] == [server_id]
    assert second_conn.files.get("/etc/systemd/system/cloudflared.service") is None
    assert second_conn.files.get("/etc/cloudflared/token.env") is None


def test_extra_connector_rejects_primary_and_duplicates(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    second_id = _add_server(box, name="node-2", host="203.0.113.20")
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Ассистент", port=8000)
    _run_job(settings, box, job_id)

    async def run() -> None:
        async with get_session_factory()() as db:
            with pytest.raises(ApiError) as primary:
                await service.add_connector(db, tunnel_id, {"server_id": server_id})
            assert primary.value.code == "connector_is_primary"
            await service.add_connector(db, tunnel_id, {"server_id": second_id})
            with pytest.raises(ApiError) as duplicate:
                await service.add_connector(db, tunnel_id, {"server_id": second_id})
            assert duplicate.value.code == "connector_exists"
            with pytest.raises(ApiError) as primary_remove:
                await service.remove_connector(db, tunnel_id, server_id)
            assert primary_remove.value.code == "connector_is_primary"
            await db.rollback()

    asyncio.run(run())


def test_extra_connector_rejects_server_with_own_tunnel(tmp_path, monkeypatch) -> None:
    settings, box, server_id = _prepare(tmp_path)
    other_id = _add_server(box, name="node-3", host="203.0.113.30")
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Ассистент", port=8000)
    _run_job(settings, box, job_id)
    other_tunnel, other_job = _new_tunnel(settings, box, other_id, name="Другой", port=8001)
    _run_job(settings, box, other_job)

    async def run() -> None:
        async with get_session_factory()() as db:
            with pytest.raises(ApiError) as conflict:
                await service.add_connector(db, tunnel_id, {"server_id": other_id})
            assert conflict.value.code == "connector_server_conflict"
            await db.rollback()

    asyncio.run(run())


def test_delete_external_tunnel_cleans_cloudflare(tmp_path, monkeypatch) -> None:
    settings, box, _ = _prepare(tmp_path)
    fake = FakeCloudflare()
    fake.connections = 0
    _patch_cloudflare(monkeypatch, fake)

    async def no_ssh(**kwargs):  # noqa: ANN001, ARG001
        raise AssertionError("внешний туннель не может ходить по SSH")

    monkeypatch.setattr(ssh, "connect", no_ssh)
    tunnel_id, job_id = _new_tunnel(settings, box, None, name="Ноутбук", port=8088)
    _run_job(settings, box, job_id)
    delete_job = _delete(settings, box, tunnel_id, "Ноутбук")
    _run_job(settings, box, delete_job)

    tunnel, job = _fetch(tunnel_id)
    assert job.status == "succeeded", job.error
    assert tunnel is None
    assert fake.dns == {}
    assert fake.deleted_tunnels == ["tunnel-1"]
    assert "tunnel-1" in fake.dropped_connections
    assert fake.configs == {}


def test_server_tunnel_delete_pushes_ingress_for_remaining_routes(
    tmp_path, monkeypatch
) -> None:
    settings, box, server_id = _prepare(tmp_path)
    second_id = _add_server(box, name="node-2", host="203.0.113.20")
    fake = FakeCloudflare()
    first_conn = FakeConnection()
    second_conn = FakeConnection()
    _patch_ssh_multi(
        monkeypatch, {"203.0.113.10": first_conn, "203.0.113.20": second_conn}
    )
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Ассистент", port=8000)
    _run_job(settings, box, job_id)

    async def add() -> int:
        async with get_session_factory()() as db:
            _, job = await service.add_connector(db, tunnel_id, {"server_id": second_id})
            return job.id

    _run_job(settings, box, asyncio.run(add()))

    # the extra connector can be added to an external tunnel? no: it has its own
    # tunnel above; instead delete this tunnel and make sure every connector unit
    # and the Cloudflare tunnel are removed.
    delete_job = _delete(settings, box, tunnel_id, "Ассистент")
    _run_job(settings, box, delete_job)
    assert _fetch(tunnel_id)[0] is None
    assert fake.deleted_tunnels == ["tunnel-1"]
    assert first_conn.files.get("/etc/systemd/system/cloudflared.service") is None
    assert second_conn.files.get("/etc/systemd/system/cloudflared.service") is None

    async def rows() -> tuple[list, list]:
        async with get_session_factory()() as db:
            services = list((await db.scalars(select(CloudflareServer))).all())
            connectors = list((await db.scalars(select(CloudflareConnector))).all())
            return services, connectors

    assert asyncio.run(rows()) == ([], [])


def test_delete_server_cascades_tunnels_and_connectors(tmp_path, monkeypatch) -> None:
    from sqlalchemy import delete

    settings, box, server_id = _prepare(tmp_path)
    fake = FakeCloudflare()
    conn = FakeConnection()
    _patch_ssh(monkeypatch, conn)
    _patch_cloudflare(monkeypatch, fake)

    tunnel_id, job_id = _new_tunnel(settings, box, server_id, name="Ассистент", port=8000)
    _run_job(settings, box, job_id)

    async def run() -> tuple[list, list, list]:
        async with get_session_factory()() as db:
            await db.execute(delete(Server).where(Server.id == server_id))
            await db.commit()
            tunnels = list((await db.scalars(select(CloudflareTunnel))).all())
            services = list((await db.scalars(select(CloudflareServer))).all())
            connectors = list((await db.scalars(select(CloudflareConnector))).all())
            return tunnels, services, connectors

    assert asyncio.run(run()) == ([], [], [])
