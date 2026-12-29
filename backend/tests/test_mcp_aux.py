from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select

from app.core.crypto import SecretBox
from app.core.db import get_session_factory
from app.core.security import new_uuid, verify_password
from app.core.timeutils import utcnow
from app.mcp.keys import create_key
from app.models.auth import AuthSession, User
from app.models.ops import Event, Incident, Job, MetricsBucket
from app.models.routing import Client
from app.models.servers import Server, ServerSecret
from app.models.tunnels import (
    CloudflareConnector,
    CloudflareServer,
    CloudflareSettings,
    CloudflareTunnel,
)
from app.services import cloudflare_tunnels as cf_service
from app.services import ssh
from tests.conftest import ADMIN_PASSWORD
from tests.mcp_support import mcp_session, result_json, running_app
from tests.test_cloudflare_tunnels import FakeCloudflare


class FakeConn:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


async def fetch_events(kind: str) -> list[Event]:
    async with get_session_factory()() as db:
        return list(
            (await db.scalars(select(Event).where(Event.kind == kind).order_by(Event.id))).all()
        )


async def seed_entry_server(box: SecretBox, name: str = "entry-1") -> int:
    async with get_session_factory()() as db:
        server = Server(
            name=name,
            host="203.0.113.10",
            ssh_user="root",
            auth_type="password",
            secret_enc=box.encrypt("ssh-password"),
            roles="entry",
            status="online",
            base_dir="/root/config/vpn",
        )
        db.add(server)
        await db.flush()
        db.add(
            ServerSecret(
                server_id=server.id,
                reality_private_key_enc=box.encrypt("reality-secret"),
                reality_public_key="public-key",
                short_ids_json=["abcd1234"],
                interconnect_uuid_enc=box.encrypt(str(new_uuid())),
                real_dest="example.com",
                real_sni="example.com",
            )
        )
        await db.commit()
        return server.id


async def seed_server(name: str) -> int:
    async with get_session_factory()() as db:
        server = Server(name=name, host="203.0.113.50", roles="exit", status="online")
        db.add(server)
        await db.commit()
        return server.id


async def seed_client(name: str, **kwargs: Any) -> int:
    async with get_session_factory()() as db:
        client = Client(
            name=name,
            uuid=str(new_uuid()),
            email_tag=f"{name}@vpn",
            sub_token=f"sub-{name}",
            **kwargs,
        )
        db.add(client)
        await db.commit()
        return client.id


async def seed_cloudflare_settings(box: SecretBox) -> None:
    async with get_session_factory()() as db:
        db.add(
            CloudflareSettings(
                id=1,
                api_token_enc=box.encrypt("cf-token-abcd"),
                api_token_last4="abcd",
                zone_id="zone-1",
                zone_name="example.com",
                account_id="acc",
                token_valid=True,
            )
        )
        await db.commit()


async def seed_external_tunnel(
    name: str,
    *,
    slug: str,
    status: str = "active",
    cf_tunnel_id: str = "tunnel-1",
    port: int = 8088,
) -> tuple[int, int]:
    async with get_session_factory()() as db:
        service_row = CloudflareServer(
            server_id=None,
            cf_tunnel_id=cf_tunnel_id,
            tunnel_name=f"panel-ext-{slug}",
            account_id="acc",
            config_src="cloudflare",
        )
        db.add(service_row)
        await db.flush()
        tunnel = CloudflareTunnel(
            cloudflare_server_id=service_row.id,
            name=name,
            slug=slug,
            hostname=f"{slug}.example.com",
            port=port,
            status=status,
            zone_id="zone-1",
        )
        db.add(tunnel)
        await db.commit()
        return service_row.id, tunnel.id


async def test_clients_tools_happy_path_and_audit(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        box = app.state.secret_box
        server_id = await seed_entry_server(box)
        token = await create_key("clients", ["clients:read", "clients:write"])
        key_id = int(token.split("_", 2)[1])
        async with mcp_session(app, token) as session:
            created = await session.call_tool(
                "clients_create",
                {"name": "phone", "traffic_limit_bytes": 1024, "idempotency_key": "client-1"},
            )
            assert created.is_error is False, result_json(created)
            payload = result_json(created)
            client_id = payload["id"]
            assert payload["name"] == "phone"
            assert payload["traffic_limit_bytes"] == 1024
            assert payload["uuid"]
            assert payload["sub_token"]
            repeat = await session.call_tool(
                "clients_create",
                {"name": "phone", "traffic_limit_bytes": 1024, "idempotency_key": "client-1"},
            )
            assert result_json(repeat) == payload
            async with get_session_factory()() as db:
                clients_count = int(await db.scalar(select(func.count(Client.id))) or 0)
            assert clients_count == 1

            fetched = await session.call_tool("clients_get", {"client_id": client_id})
            assert fetched.is_error is False
            assert result_json(fetched)["name"] == "phone"

            updated = await session.call_tool(
                "clients_update",
                {"client_id": client_id, "name": "phone-2", "enabled": False},
            )
            assert updated.is_error is False, result_json(updated)
            assert result_json(updated)["name"] == "phone-2"
            assert result_json(updated)["enabled"] is False
            cleared = await session.call_tool(
                "clients_update",
                {"client_id": client_id, "traffic_limit_bytes": None},
            )
            assert cleared.is_error is False, result_json(cleared)
            assert result_json(cleared)["traffic_limit_bytes"] is None
            async with get_session_factory()() as db:
                row = await db.get(Client, client_id)
                assert row is not None
                assert row.name == "phone-2"
                assert row.enabled is False

            stats = await session.call_tool("clients_stats", {"client_id": client_id})
            assert stats.is_error is False
            stats_payload = result_json(stats)
            assert set(stats_payload["traffic"]) == {"24h", "7d", "30d"}

            link = await session.call_tool("clients_link", {"client_id": client_id})
            assert link.is_error is False, result_json(link)
            link_payload = result_json(link)
            assert link_payload["url"].startswith("vless://")
            assert link_payload["server_id"] == server_id

            connection = await session.call_tool(
                "clients_connection", {"client_id": client_id}
            )
            assert connection.is_error is False, result_json(connection)
            connection_payload = result_json(connection)
            assert connection_payload["host"] == "203.0.113.10"
            assert connection_payload["smart"]["subscription_url"].endswith(
                f"/sub/{payload['sub_token']}"
            )
            assert connection_payload["variants"]

            qr = await session.call_tool("clients_qr", {"client_id": client_id, "mode": "vless"})
            assert qr.is_error is False, result_json(qr)
            assert "<svg" in result_json(qr)["svg"]
            qr_smart = await session.call_tool(
                "clients_qr", {"client_id": client_id, "mode": "smart"}
            )
            assert qr_smart.is_error is False
            assert "<svg" in result_json(qr_smart)["svg"]

            profile_smart = await session.call_tool(
                "clients_profile", {"client_id": client_id, "mode": "smart"}
            )
            assert profile_smart.is_error is False, result_json(profile_smart)
            assert result_json(profile_smart)["profile"]["outbounds"][0]["type"] == "vless"
            profile_vless = await session.call_tool(
                "clients_profile", {"client_id": client_id, "mode": "vless"}
            )
            assert profile_vless.is_error is False
            assert result_json(profile_vless)["url"].startswith("vless://")

            listing = await session.call_tool("clients_list", {"limit": 10})
            assert listing.is_error is False
            items = result_json(listing)["items"]
            assert [item["name"] for item in items] == ["phone-2"]
            assert items[0]["traffic_bytes"] == 0

        created_events = await fetch_events("mcp.clients_create")
        assert len(created_events) == 1
        assert created_events[0].actor == f"agent:{key_id}"
        assert created_events[0].payload_json["arguments"]["name"] == "phone"
        assert created_events[0].payload_json["result_code"] == "ok"
        assert created_events[0].payload_json["result"]["id"] == client_id
        update_events = await fetch_events("mcp.clients_update")
        assert len(update_events) == 2
        assert update_events[0].actor == f"agent:{key_id}"
        audit_json = json.dumps(update_events[0].payload_json, ensure_ascii=False)
        assert "ssh-password" not in audit_json
        assert "reality-secret" not in audit_json


async def test_clients_scope_validation_and_not_found(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        reader = await create_key("clients-reader", ["clients:read"])
        writer = await create_key("clients-writer", ["clients:write"])
        async with mcp_session(app, reader) as session:
            forbidden = await session.call_tool("clients_create", {"name": "blocked"})
            assert forbidden.is_error is True
            forbidden_payload = result_json(forbidden)
            assert forbidden_payload["code"] == "forbidden"
            assert forbidden_payload["details"]["required_scope"] == "clients:write"
            assert "clients:write" in forbidden_payload["message"]
            missing = await session.call_tool("clients_get", {"client_id": 999})
            assert missing.is_error is True
            missing_payload = result_json(missing)
            assert missing_payload["code"] == "not_found"
            assert missing_payload["message"] == "Клиент не найден"
            assert missing_payload["details"] == {"entity": "client", "id": 999}
            bad_cursor = await session.call_tool("clients_list", {"cursor": "%%%invalid"})
            assert result_json(bad_cursor)["code"] == "validation_failed"
        async with mcp_session(app, writer) as session:
            validation = await session.call_tool("clients_create", {})
            assert validation.is_error is True
            validation_payload = result_json(validation)
            assert validation_payload["code"] == "validation_failed"
            fields = {
                item["field"]: item["message"]
                for item in validation_payload["details"]["fields"]
            }
            assert fields["name"] == "Обязательное поле"
            extra = await session.call_tool("clients_create", {"name": "x", "unknown": 1})
            extra_payload = result_json(extra)
            assert extra_payload["code"] == "validation_failed"
            extra_fields = {
                item["field"]: item["message"]
                for item in extra_payload["details"]["fields"]
            }
            assert extra_fields["unknown"] == "Неизвестное поле"
        async with get_session_factory()() as db:
            clients_count = int(await db.scalar(select(func.count(Client.id))) or 0)
        assert clients_count == 0
        assert await fetch_events("mcp.clients_create") == []


async def test_clients_delete_confirmation_danger_scope_and_audit(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        first_id = await seed_client("first")
        second_id = await seed_client("second")
        danger = await create_key("clients-danger", ["clients:danger"])
        danger_key_id = int(danger.split("_", 2)[1])
        writer = await create_key("clients-writer", ["clients:write"])
        async with mcp_session(app, writer) as session:
            forbidden = await session.call_tool(
                "clients_delete", {"client_id": second_id, "confirm": True}
            )
            assert result_json(forbidden)["code"] == "forbidden"
            assert result_json(forbidden)["details"]["required_scope"] == "clients:danger"
        async with get_session_factory()() as db:
            assert await db.get(Client, second_id) is not None
        assert await fetch_events("mcp.clients_delete") == []
        async with mcp_session(app, danger) as session:
            no_confirm = await session.call_tool("clients_delete", {"client_id": first_id})
            no_confirm_payload = result_json(no_confirm)
            assert no_confirm_payload["code"] == "confirmation_required"
            assert no_confirm_payload["details"]["required_argument"] == "confirm"
            async with get_session_factory()() as db:
                assert await db.get(Client, first_id) is not None
            deleted = await session.call_tool(
                "clients_delete", {"client_id": first_id, "confirm": True}
            )
            assert deleted.is_error is False, result_json(deleted)
            assert result_json(deleted) == {"deleted": True, "client_id": first_id}
            async with get_session_factory()() as db:
                assert await db.get(Client, first_id) is None
            absent = await session.call_tool(
                "clients_delete", {"client_id": 999, "confirm": True}
            )
            absent_payload = result_json(absent)
            assert absent_payload["code"] == "not_found"
            assert absent_payload["details"] == {"entity": "client", "id": 999}
        async with mcp_session(app, danger) as session:
            deleted = await session.call_tool(
                "clients_delete", {"client_id": second_id, "confirm": True}
            )
            assert deleted.is_error is False
        events = await fetch_events("mcp.clients_delete")
        ok_events = [event for event in events if (event.payload_json or {}).get("result_code") == "ok"]
        assert len(ok_events) == 2
        audit = next(
            event
            for event in ok_events
            if event.payload_json["arguments"]["client_id"] == second_id
        )
        assert audit.actor == f"agent:{danger_key_id}"
        assert audit.payload_json["arguments"]["client_id"] == second_id
        assert audit.payload_json["arguments"]["confirm"] is True
        assert audit.payload_json["result_code"] == "ok"


async def test_clients_list_pagination(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        for name in ("one", "two", "three"):
            await seed_client(name)
        token = await create_key("clients-reader", ["clients:read"])
        async with mcp_session(app, token) as session:
            first = result_json(await session.call_tool("clients_list", {"limit": 2}))
            assert [item["name"] for item in first["items"]] == ["one", "two"]
            assert first["next_cursor"]
            second = result_json(
                await session.call_tool(
                    "clients_list", {"limit": 2, "cursor": first["next_cursor"]}
                )
            )
            assert [item["name"] for item in second["items"]] == ["three"]
            assert "next_cursor" not in second
        assert await fetch_events("mcp.clients_list") == []


async def test_tunnels_list_tool_and_pagination(tmp_path) -> None:
    class FakeManager:
        def snapshot(self) -> dict:
            return {
                "enabled": True,
                "remote_port": 18080,
                "dest_port": 8000,
                "servers": [
                    {
                        "server_id": index,
                        "name": f"node-{index}",
                        "host": f"203.0.113.{index}",
                        "state": "up",
                        "detail": "",
                        "since": "2026-01-01T00:00:00+00:00",
                        "connected_at": "2026-01-01T00:00:00+00:00",
                    }
                    for index in range(1, 4)
                ],
            }

    async with running_app(tmp_path) as (app, settings):
        token = await create_key("tunnels-reader", ["tunnels:read"])
        async with mcp_session(app, token) as session:
            disabled = result_json(await session.call_tool("tunnels_list", {}))
            assert disabled == {
                "enabled": False,
                "remote_port": None,
                "dest_port": None,
                "servers": [],
            }
            app.state.tunnel_manager = FakeManager()
            first = result_json(await session.call_tool("tunnels_list", {"limit": 2}))
            assert first["enabled"] is True
            assert [item["server_id"] for item in first["servers"]] == [1, 2]
            assert first["next_cursor"]
            second = result_json(
                await session.call_tool(
                    "tunnels_list", {"limit": 2, "cursor": first["next_cursor"]}
                )
            )
            assert [item["server_id"] for item in second["servers"]] == [3]
            assert "next_cursor" not in second


async def test_cf_settings_masking_audit_and_forbidden(tmp_path, monkeypatch) -> None:
    fake = FakeCloudflare()
    monkeypatch.setattr(cf_service, "make_client", lambda token: fake)
    async with running_app(tmp_path) as (app, settings):
        reader = await create_key("cf-reader", ["cloudflare:read"])
        writer = await create_key("cf-writer", ["cloudflare:write"])
        writer_key_id = int(writer.split("_", 2)[1])
        async with mcp_session(app, reader) as session:
            state = result_json(await session.call_tool("cf_tunnels_settings_get", {}))
            assert state["configured"] is False
            assert state["api_token_masked"] is None
            forbidden = await session.call_tool(
                "cf_tunnels_settings_update", {"api_token": "cf-token-abcd"}
            )
            assert forbidden.is_error is True
            forbidden_payload = result_json(forbidden)
            assert forbidden_payload["code"] == "forbidden"
            assert forbidden_payload["details"]["required_scope"] == "cloudflare:write"
        async with get_session_factory()() as db:
            assert await db.get(CloudflareSettings, 1) is None
        assert await fetch_events("mcp.cf_tunnels_settings_update") == []
        async with mcp_session(app, writer) as session:
            updated = await session.call_tool(
                "cf_tunnels_settings_update", {"api_token": "cf-token-abcd"}
            )
            assert updated.is_error is False, result_json(updated)
            updated_payload = result_json(updated)
            assert updated_payload["configured"] is True
            assert updated_payload["api_token_masked"] == "****abcd"
            assert updated_payload["zone_name"] == "example.com"
            assert "cf-token-abcd" not in updated.content[0].text
            checked = await session.call_tool("cf_tunnels_settings_check", {})
            assert checked.is_error is False, result_json(checked)
            assert result_json(checked)["token_valid"] is True
            validation = await session.call_tool(
                "cf_tunnels_settings_update", {"unexpected": "x"}
            )
            assert result_json(validation)["code"] == "validation_failed"
        async with get_session_factory()() as db:
            row = await db.get(CloudflareSettings, 1)
            assert row is not None
            assert row.api_token_enc != "cf-token-abcd"
            assert app.state.secret_box.decrypt(row.api_token_enc or "") == "cf-token-abcd"
        events = await fetch_events("mcp.cf_tunnels_settings_update")
        assert len(events) == 1
        audit = events[0]
        assert audit.actor == f"agent:{writer_key_id}"
        assert audit.payload_json["arguments"]["api_token"] == "***"
        assert audit.payload_json["result"]["api_token_masked"] == "****abcd"
        assert audit.payload_json["result_code"] == "ok"
        serialized = json.dumps(audit.payload_json, ensure_ascii=False)
        assert "cf-token-abcd" not in serialized
        check_events = await fetch_events("mcp.cf_tunnels_settings_check")
        assert len(check_events) == 1
        assert "cf-token-abcd" not in json.dumps(check_events[0].payload_json, ensure_ascii=False)


async def test_cf_ports_probe_and_server_not_found(tmp_path, monkeypatch) -> None:
    async with running_app(tmp_path) as (app, settings):
        server_id = await seed_entry_server(app.state.secret_box)
        conn = FakeConn()

        async def fake_run(conn_arg, command, *, sudo=False, input_data=None, timeout=120):
            if "ss -lntp" in command:
                output = (
                    "State Recv-Q Send-Q Local Address:Port Peer Address:Port Process\n"
                    'LISTEN 0 128 127.0.0.1:8000 0.0.0.0:* users:(("python3",pid=3,fd=3))\n'
                )
                return ssh.SSHResult(0, output, "")
            if "curl" in command:
                return ssh.SSHResult(0, "200", "")
            return ssh.SSHResult(0, "", "")

        async def fake_connect(**kwargs):
            return conn

        monkeypatch.setattr(ssh, "run", fake_run)
        monkeypatch.setattr(ssh, "connect", fake_connect)
        reader = await create_key("cf-reader", ["cloudflare:read"])
        writer = await create_key("cf-writer", ["cloudflare:write"])
        writer_key_id = int(writer.split("_", 2)[1])
        async with mcp_session(app, reader) as session:
            ports = await session.call_tool("cf_tunnels_ports", {"server_id": server_id})
            assert ports.is_error is False, result_json(ports)
            payload = result_json(ports)
            assert payload["server_id"] == server_id
            assert [item["port"] for item in payload["ports"]] == [8000]
            missing = await session.call_tool("cf_tunnels_ports", {"server_id": 999})
            missing_payload = result_json(missing)
            assert missing_payload["code"] == "not_found"
            assert missing_payload["details"] == {"entity": "server", "id": 999}
        async with mcp_session(app, writer) as session:
            probe = await session.call_tool(
                "cf_tunnels_probe", {"server_id": server_id, "port": 8000}
            )
            assert probe.is_error is False, result_json(probe)
            probe_payload = result_json(probe)
            assert probe_payload["reachable"] is True
            assert probe_payload["http_code"] == 200
            assert probe_payload["warnings"] == []
            validation = await session.call_tool(
                "cf_tunnels_probe", {"server_id": server_id, "port": 70000}
            )
            assert result_json(validation)["code"] == "validation_failed"
        probe_events = await fetch_events("mcp.cf_tunnels_probe")
        ok_probes = [
            event
            for event in probe_events
            if (event.payload_json or {}).get("result_code") == "ok"
        ]
        assert len(ok_probes) == 1
        assert ok_probes[0].actor == f"agent:{writer_key_id}"
        assert ok_probes[0].payload_json["arguments"]["port"] == 8000


async def test_cf_tunnels_create_idempotency_list_get(tmp_path, monkeypatch) -> None:
    fake = FakeCloudflare()
    monkeypatch.setattr(cf_service, "make_client", lambda token: fake)
    async with running_app(tmp_path) as (app, settings):
        box = app.state.secret_box
        await seed_cloudflare_settings(box)
        server_id = await seed_entry_server(box)
        app.state.job_runner.start = lambda job_id: None
        token = await create_key("cf", ["cloudflare:read", "cloudflare:write"])
        key_id = int(token.split("_", 2)[1])
        async with mcp_session(app, token) as session:
            arguments = {"name": "Ext", "port": 8088, "idempotency_key": "cf-1"}
            first = await session.call_tool("cf_tunnels_create", arguments)
            assert first.is_error is False, result_json(first)
            payload = result_json(first)
            tunnel_id = payload["tunnel"]["id"]
            assert payload["tunnel"]["kind"] == "external"
            assert payload["tunnel"]["server_id"] is None
            assert payload["tunnel"]["status"] == "creating"
            assert payload["status"] == "queued"
            assert payload["job_id"] > 0
            repeat = await session.call_tool("cf_tunnels_create", arguments)
            assert result_json(repeat) == payload
            async with get_session_factory()() as db:
                tunnels_count = int(
                    await db.scalar(select(func.count(CloudflareTunnel.id))) or 0
                )
                job = await db.get(Job, payload["job_id"])
                assert job is not None
                assert job.type == "tunnel_create"
            assert tunnels_count == 1
            second = await session.call_tool(
                "cf_tunnels_create", {"name": "Ext-2", "port": 8089}
            )
            assert second.is_error is False, result_json(second)
            reserved = await session.call_tool(
                "cf_tunnels_create",
                {"name": "Bad", "port": 22, "server_id": server_id},
            )
            assert result_json(reserved)["code"] == "port_reserved"
            validation = await session.call_tool(
                "cf_tunnels_create", {"name": "Bad", "port": 70000}
            )
            assert result_json(validation)["code"] == "validation_failed"

            listing = result_json(await session.call_tool("cf_tunnels_list", {"limit": 1}))
            assert len(listing["items"]) == 1
            assert listing["next_cursor"]
            next_page = result_json(
                await session.call_tool(
                    "cf_tunnels_list", {"limit": 1, "cursor": listing["next_cursor"]}
                )
            )
            assert len(next_page["items"]) == 1
            assert "next_cursor" not in next_page

            fetched = await session.call_tool("cf_tunnels_get", {"tunnel_id": tunnel_id})
            assert fetched.is_error is False
            assert result_json(fetched)["name"] == "Ext"
            missing = await session.call_tool("cf_tunnels_get", {"tunnel_id": 999})
            missing_payload = result_json(missing)
            assert missing_payload["code"] == "not_found"
            assert missing_payload["details"] == {"entity": "cloudflare_tunnel", "id": 999}
        events = await fetch_events("mcp.cf_tunnels_create")
        ok_events = [event for event in events if (event.payload_json or {}).get("result_code") == "ok"]
        assert len(ok_events) == 2
        assert all(event.actor == f"agent:{key_id}" for event in ok_events)
        assert [event.payload_json["arguments"]["name"] for event in ok_events] == ["Ext", "Ext-2"]
        error_events = [
            event for event in events if (event.payload_json or {}).get("result_code") == "port_reserved"
        ]
        assert len(error_events) == 1


async def test_cf_tunnel_actions_check_operations(tmp_path, monkeypatch) -> None:
    fake = FakeCloudflare()
    fake.tunnels["tunnel-1"] = {
        "id": "tunnel-1",
        "name": "panel-ext-ext",
        "config_src": "cloudflare",
    }
    fake.connections = 1

    async def origin_ok(hostname, **kwargs):
        return 200, ""

    monkeypatch.setattr(cf_service, "make_client", lambda token: fake)
    monkeypatch.setattr(cf_service, "probe_origin", origin_ok)
    async with running_app(tmp_path) as (app, settings):
        box = app.state.secret_box
        await seed_cloudflare_settings(box)
        service_id, tunnel_id = await seed_external_tunnel(
            "Ext", slug="ext", status="degraded", cf_tunnel_id="tunnel-1"
        )
        async def seed_jobs() -> None:
            async with get_session_factory()() as db:
                for _ in range(3):
                    db.add(
                        Job(
                            type="tunnel_create",
                            payload_json={"tunnel_id": tunnel_id, "action": "create"},
                            status="succeeded",
                        )
                    )
                await db.commit()

        await seed_jobs()
        reader = await create_key("cf-reader", ["cloudflare:read"])
        writer = await create_key("cf-writer", ["cloudflare:write"])
        writer_key_id = int(writer.split("_", 2)[1])
        async with mcp_session(app, reader) as session:
            forbidden = await session.call_tool(
                "cf_tunnels_actions",
                {"tunnel_id": tunnel_id, "action": "pause"},
            )
            assert result_json(forbidden)["code"] == "forbidden"
            missing = await session.call_tool("cf_tunnels_get", {"tunnel_id": 999})
            assert result_json(missing)["code"] == "not_found"
            ops_first = result_json(
                await session.call_tool(
                    "cf_tunnels_operations", {"tunnel_id": tunnel_id, "limit": 2}
                )
            )
            assert len(ops_first["items"]) == 2
            assert ops_first["next_cursor"]
            ops_next = result_json(
                await session.call_tool(
                    "cf_tunnels_operations",
                    {"tunnel_id": tunnel_id, "limit": 2, "cursor": ops_first["next_cursor"]},
                )
            )
            assert len(ops_next["items"]) == 1
            assert "next_cursor" not in ops_next
            missing_ops = await session.call_tool(
                "cf_tunnels_operations", {"tunnel_id": 999}
            )
            assert result_json(missing_ops)["code"] == "not_found"
            connectors = result_json(
                await session.call_tool("cf_tunnels_connectors_list", {"tunnel_id": tunnel_id})
            )
            assert connectors["tunnel_id"] == tunnel_id
            assert connectors["items"] == []
        async with mcp_session(app, writer) as session:
            checked = await session.call_tool("cf_tunnels_check", {"tunnel_id": tunnel_id})
            assert checked.is_error is False, result_json(checked)
            assert result_json(checked)["tunnel"]["status"] == "active"
            paused = await session.call_tool(
                "cf_tunnels_actions", {"tunnel_id": tunnel_id, "action": "pause"}
            )
            assert paused.is_error is False, result_json(paused)
            assert result_json(paused)["tunnel"]["status"] == "paused"
            resumed = await session.call_tool(
                "cf_tunnels_actions", {"tunnel_id": tunnel_id, "action": "resume"}
            )
            assert resumed.is_error is False, result_json(resumed)
            assert result_json(resumed)["tunnel"]["status"] == "active"
            bad_action = await session.call_tool(
                "cf_tunnels_actions", {"tunnel_id": tunnel_id, "action": "explode"}
            )
            assert result_json(bad_action)["code"] == "validation_failed"
        async with get_session_factory()() as db:
            tunnel = await db.get(CloudflareTunnel, tunnel_id)
            assert tunnel is not None
            assert tunnel.status == "active"
        action_events = await fetch_events("mcp.cf_tunnels_actions")
        assert len(action_events) == 2
        assert action_events[0].actor == f"agent:{writer_key_id}"
        assert action_events[0].payload_json["arguments"]["action"] == "pause"
        assert action_events[0].payload_json["result_code"] == "ok"
        check_events = await fetch_events("mcp.cf_tunnels_check")
        assert len(check_events) == 1
        assert check_events[0].actor == f"agent:{writer_key_id}"


async def test_cf_connector_command_one_time_token_and_audit_masking(
    tmp_path, monkeypatch, capsys
) -> None:
    connector_token = "connector-secret-xyz"
    fake = FakeCloudflare()
    fake.tunnels["tunnel-1"] = {
        "id": "tunnel-1",
        "name": "panel-ext-ext",
        "config_src": "cloudflare",
    }
    fake.tokens["tunnel-1"] = connector_token
    monkeypatch.setattr(cf_service, "make_client", lambda token: fake)
    async with running_app(tmp_path) as (app, settings):
        box = app.state.secret_box
        await seed_cloudflare_settings(box)
        _, tunnel_id = await seed_external_tunnel("Ext", slug="ext", cf_tunnel_id="tunnel-1")
        danger = await create_key("cf-danger", ["cloudflare:danger", "events:read"])
        danger_key_id = int(danger.split("_", 2)[1])
        writer = await create_key("cf-writer", ["cloudflare:write"])
        async with mcp_session(app, writer) as session:
            forbidden = await session.call_tool(
                "cf_tunnels_connector_command", {"tunnel_id": tunnel_id, "confirm": True}
            )
            assert result_json(forbidden)["code"] == "forbidden"
            assert result_json(forbidden)["details"]["required_scope"] == "cloudflare:danger"
        async with mcp_session(app, danger) as session:
            no_confirm = await session.call_tool(
                "cf_tunnels_connector_command", {"tunnel_id": tunnel_id}
            )
            no_confirm_payload = result_json(no_confirm)
            assert no_confirm_payload["code"] == "confirmation_required"
            assert connector_token not in no_confirm.content[0].text
            confirmed = await session.call_tool(
                "cf_tunnels_connector_command", {"tunnel_id": tunnel_id, "confirm": True}
            )
            assert confirmed.is_error is False, result_json(confirmed)
            payload = result_json(confirmed)
            assert payload["token"] == connector_token
            assert payload["commands"]
            for command in payload["commands"].values():
                assert connector_token in command
                assert "***" not in command
            audit_read = await session.call_tool(
                "events_list", {"kind": "mcp.cf_tunnels_connector_command", "limit": 10}
            )
            assert audit_read.is_error is False, result_json(audit_read)
            audit_items = result_json(audit_read)["items"]
            assert len(audit_items) == 1
            assert audit_items[0]["actor"] == f"agent:{danger_key_id}"
            assert "result" not in audit_items[0]["payload"]
            assert connector_token not in json.dumps(audit_items, ensure_ascii=False)
        events = await fetch_events("mcp.cf_tunnels_connector_command")
        assert len(events) == 1
        audit = events[0]
        assert audit.actor == f"agent:{danger_key_id}"
        assert audit.payload_json["arguments"]["tunnel_id"] == tunnel_id
        assert audit.payload_json["result_code"] == "ok"
        assert "result" not in audit.payload_json
        assert connector_token not in json.dumps(audit.payload_json, ensure_ascii=False)
        captured = capsys.readouterr()
        assert connector_token not in captured.out
        assert connector_token not in captured.err
        async with get_session_factory()() as db:
            service_row = await db.scalar(
                select(CloudflareServer).where(CloudflareServer.cf_tunnel_id == "tunnel-1")
            )
            assert service_row is not None
            assert service_row.connector_token_enc != connector_token
            assert box.decrypt(service_row.connector_token_enc or "") == connector_token


async def test_cf_delete_cleanup_confirm_and_danger_scope(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        box = app.state.secret_box
        await seed_cloudflare_settings(box)
        _, tunnel_id = await seed_external_tunnel(
            "Ext", slug="ext", cf_tunnel_id="tunnel-1"
        )
        _, cleanup_id = await seed_external_tunnel(
            "Cleanup", slug="cleanup", status="cleanup_required", cf_tunnel_id="tunnel-2"
        )
        app.state.job_runner.start = lambda job_id: None
        danger = await create_key("cf-danger", ["cloudflare:danger"])
        danger_key_id = int(danger.split("_", 2)[1])
        async with mcp_session(app, danger) as session:
            no_confirm = await session.call_tool(
                "cf_tunnels_delete", {"tunnel_id": tunnel_id, "confirm_name": "Ext"}
            )
            assert result_json(no_confirm)["code"] == "confirmation_required"
            async with get_session_factory()() as db:
                row = await db.get(CloudflareTunnel, tunnel_id)
                assert row is not None and row.status == "active"
            wrong_name = await session.call_tool(
                "cf_tunnels_delete",
                {"tunnel_id": tunnel_id, "confirm_name": "Wrong", "confirm": True},
            )
            assert result_json(wrong_name)["code"] == "confirm_mismatch"
            deleted = await session.call_tool(
                "cf_tunnels_delete",
                {"tunnel_id": tunnel_id, "confirm_name": "Ext", "confirm": True},
            )
            assert deleted.is_error is False, result_json(deleted)
            delete_payload = result_json(deleted)
            assert delete_payload["tunnel_id"] == tunnel_id
            assert delete_payload["status"] == "deleting"
            assert delete_payload["job_id"] > 0

            cleanup_no_confirm = await session.call_tool(
                "cf_tunnels_cleanup", {"tunnel_id": cleanup_id}
            )
            assert result_json(cleanup_no_confirm)["code"] == "confirmation_required"
            async with get_session_factory()() as db:
                row = await db.get(CloudflareTunnel, cleanup_id)
                assert row is not None and row.status == "cleanup_required"
            cleaned = await session.call_tool(
                "cf_tunnels_cleanup", {"tunnel_id": cleanup_id, "confirm": True}
            )
            assert cleaned.is_error is False, result_json(cleaned)
            assert result_json(cleaned)["status"] == "deleting"
            missing = await session.call_tool(
                "cf_tunnels_delete",
                {"tunnel_id": 999, "confirm_name": "X", "confirm": True},
            )
            missing_payload = result_json(missing)
            assert missing_payload["code"] == "not_found"
            assert missing_payload["details"] == {"entity": "cloudflare_tunnel", "id": 999}
        delete_events = await fetch_events("mcp.cf_tunnels_delete")
        ok_deletes = [event for event in delete_events if (event.payload_json or {}).get("result_code") == "ok"]
        assert len(ok_deletes) == 1
        assert ok_deletes[0].actor == f"agent:{danger_key_id}"
        assert ok_deletes[0].payload_json["arguments"]["confirm_name"] == "Ext"
        cleanup_events = await fetch_events("mcp.cf_tunnels_cleanup")
        ok_cleanup = [event for event in cleanup_events if (event.payload_json or {}).get("result_code") == "ok"]
        assert len(ok_cleanup) == 1
        assert ok_cleanup[0].actor == f"agent:{danger_key_id}"
        assert await fetch_events("mcp.cf_tunnels_delete") != []


async def test_cf_connectors_add_list_remove(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        box = app.state.secret_box
        await seed_cloudflare_settings(box)
        service_id, tunnel_id = await seed_external_tunnel(
            "Ext", slug="ext", cf_tunnel_id="tunnel-1"
        )
        second_server = await seed_server("connector-node")
        app.state.job_runner.start = lambda job_id: None
        writer = await create_key("cf-writer", ["cloudflare:write"])
        danger = await create_key("cf-danger", ["cloudflare:danger"])
        danger_key_id = int(danger.split("_", 2)[1])
        async with mcp_session(app, writer) as session:
            added = await session.call_tool(
                "cf_tunnels_connectors_add",
                {"tunnel_id": tunnel_id, "server_id": second_server},
            )
            assert added.is_error is False, result_json(added)
            added_payload = result_json(added)
            assert added_payload["server_id"] == second_server
            assert added_payload["job_id"] > 0
            async with get_session_factory()() as db:
                connector = await db.scalar(
                    select(CloudflareConnector).where(
                        CloudflareConnector.cf_server_id == service_id,
                        CloudflareConnector.server_id == second_server,
                    )
                )
                assert connector is not None
            listed = result_json(
                await session.call_tool("cf_tunnels_connectors_list", {"tunnel_id": tunnel_id})
            )
            assert [item["server_id"] for item in listed["items"]] == [second_server]
            remove_forbidden = await session.call_tool(
                "cf_tunnels_connectors_remove",
                {"tunnel_id": tunnel_id, "server_id": second_server, "confirm": True},
            )
            assert result_json(remove_forbidden)["code"] == "forbidden"
        async with mcp_session(app, danger) as session:
            no_confirm = await session.call_tool(
                "cf_tunnels_connectors_remove",
                {"tunnel_id": tunnel_id, "server_id": second_server},
            )
            assert result_json(no_confirm)["code"] == "confirmation_required"
            async with get_session_factory()() as db:
                connector = await db.scalar(
                    select(CloudflareConnector).where(
                        CloudflareConnector.cf_server_id == service_id,
                        CloudflareConnector.server_id == second_server,
                    )
                )
                assert connector is not None
                assert connector.status == "installing"
            removed = await session.call_tool(
                "cf_tunnels_connectors_remove",
                {"tunnel_id": tunnel_id, "server_id": second_server, "confirm": True},
            )
            assert removed.is_error is False, result_json(removed)
            assert result_json(removed)["server_id"] == second_server
            assert result_json(removed)["job_id"] > 0
            async with get_session_factory()() as db:
                connector = await db.scalar(
                    select(CloudflareConnector).where(
                        CloudflareConnector.cf_server_id == service_id,
                        CloudflareConnector.server_id == second_server,
                    )
                )
                assert connector is not None
                assert connector.status == "removing"
        add_events = await fetch_events("mcp.cf_tunnels_connectors_add")
        assert len(add_events) == 1
        remove_events = await fetch_events("mcp.cf_tunnels_connectors_remove")
        ok_remove = [event for event in remove_events if (event.payload_json or {}).get("result_code") == "ok"]
        assert len(ok_remove) == 1
        assert ok_remove[0].actor == f"agent:{danger_key_id}"


async def test_backup_tools_confirm_import_and_masking(tmp_path) -> None:
    async with running_app(
        tmp_path, backup_passphrase="correct-horse-battery-staple"
    ) as (app, settings):
        await seed_client("before-export")
        reader = await create_key("backup-reader", ["backup:read"])
        danger = await create_key("backup-danger", ["backup:danger"])
        danger_key_id = int(danger.split("_", 2)[1])
        async with mcp_session(app, reader) as session:
            info = await session.call_tool("backup_info", {})
            assert info.is_error is False
            assert result_json(info) == {"configured": True, "min_length": 8}
            forbidden = await session.call_tool("backup_export", {"confirm": True})
            assert result_json(forbidden)["code"] == "forbidden"
            assert result_json(forbidden)["details"]["required_scope"] == "backup:danger"
        exported_payload: dict = {}
        async with mcp_session(app, danger) as session:
            no_confirm = await session.call_tool("backup_export", {})
            assert result_json(no_confirm)["code"] == "confirmation_required"
            exported = await session.call_tool("backup_export", {"confirm": True})
            assert exported.is_error is False, result_json(exported)
            exported_payload = result_json(exported)
            assert exported_payload["kind"] == "vpn-panel-backup"
            assert exported_payload["data"]["clients"][0]["name"] == "before-export"
            assert exported_payload["secrets"]["token"]

            await seed_client("after-export")
            validation = await session.call_tool(
                "backup_import", {"confirm": True, "payload": {"kind": "wrong"}}
            )
            assert result_json(validation)["code"] == "invalid_backup"
            missing = await session.call_tool("backup_import", {"confirm": True})
            assert result_json(missing)["code"] == "validation_failed"
            import_no_confirm = await session.call_tool(
                "backup_import", {"payload": exported_payload}
            )
            assert result_json(import_no_confirm)["code"] == "confirmation_required"
            async with get_session_factory()() as db:
                names = [
                    row.name
                    for row in (await db.scalars(select(Client).order_by(Client.id))).all()
                ]
            assert names == ["before-export", "after-export"]
            imported = await session.call_tool(
                "backup_import", {"confirm": True, "payload": exported_payload}
            )
            assert imported.is_error is False, result_json(imported)
            imported_payload = result_json(imported)
            assert imported_payload["counts"]["clients"] == 1
            assert imported_payload["relogin_required"] is True
        async with get_session_factory()() as db:
            names = [
                row.name for row in (await db.scalars(select(Client).order_by(Client.id))).all()
            ]
        assert names == ["before-export"]
        export_events = await fetch_events("mcp.backup_export")
        ok_exports = [event for event in export_events if (event.payload_json or {}).get("result_code") == "ok"]
        assert len(ok_exports) == 1
        audit = ok_exports[0]
        assert audit.actor == f"agent:{danger_key_id}"
        assert audit.payload_json["result"]["secrets"]["token"] == "***"
        assert audit.payload_json["result"]["data"]["users"][0]["password_hash"] == "***"
        audit_json = json.dumps(audit.payload_json, ensure_ascii=False)
        assert exported_payload["secrets"]["token"] not in audit_json
        import_events = await fetch_events("mcp.backup_import")
        ok_imports = [event for event in import_events if (event.payload_json or {}).get("result_code") == "ok"]
        assert len(ok_imports) == 1
        assert ok_imports[0].actor == f"agent:{danger_key_id}"


async def test_health_settings_events_jobs_incidents(tmp_path) -> None:
    async with running_app(
        tmp_path, backup_passphrase="correct-horse-battery-staple"
    ) as (app, settings):
        server_id = await seed_server("node-a")
        async def seed_rows() -> tuple[int, int, int]:
            async with get_session_factory()() as db:
                for index in range(3):
                    db.add(
                        Incident(
                            kind="node_offline",
                            severity="warning",
                            subject=f"node-{index}",
                            status="open",
                            created_at=utcnow() + timedelta(seconds=index),
                        )
                    )
                    db.add(
                        Job(
                            type="agent_update",
                            server_id=server_id,
                            payload_json={},
                            status="succeeded",
                        )
                    )
                    db.add(Event(kind="aux_test_event", actor="test", payload_json={"n": index}))
                await db.commit()
                incidents = list(
                    (await db.scalars(select(Incident).order_by(Incident.id))).all()
                )
                jobs = list((await db.scalars(select(Job).order_by(Job.id))).all())
                return incidents[0].id, jobs[0].id, jobs[-1].id

        first_incident, first_job, last_job = await seed_rows()
        reader = await create_key(
            "aux-reader",
            [
                "health:read",
                "settings:read",
                "events:read",
                "jobs:read",
                "incidents:read",
            ],
        )
        writer = await create_key("aux-writer", ["incidents:write"])
        writer_key_id = int(writer.split("_", 2)[1])
        async with mcp_session(app, reader) as session:
            health = await session.call_tool("health_get", {})
            assert health.is_error is False
            assert result_json(health) == {
                "status": "ok",
                "db": "ok",
                "version": settings.version,
            }
            settings_result = await session.call_tool("settings_get", {})
            assert settings_result.is_error is False
            settings_payload = result_json(settings_result)
            assert settings_payload["panel"]["app_env"] == "test"
            assert settings_payload["versions"]["panel"] == settings.version
            assert settings_payload["backup"] == {"configured": True, "min_length": 8}
            assert settings_payload["cloudflare"]["configured"] is False
            assert settings_payload["security"]["users"] == 1
            serialized_settings = json.dumps(settings_payload, ensure_ascii=False)
            assert settings.password not in serialized_settings
            assert settings.secret_key not in serialized_settings
            assert settings.encryption_key not in serialized_settings

            events_first = result_json(
                await session.call_tool(
                    "events_list", {"kind": "aux_test_event", "limit": 2}
                )
            )
            assert [item["payload"]["n"] for item in events_first["items"]] == [2, 1]
            assert events_first["next_cursor"]
            events_next = result_json(
                await session.call_tool(
                    "events_list",
                    {
                        "kind": "aux_test_event",
                        "limit": 2,
                        "cursor": events_first["next_cursor"],
                    },
                )
            )
            assert [item["payload"]["n"] for item in events_next["items"]] == [0]
            assert "next_cursor" not in events_next

            jobs_first = result_json(await session.call_tool("jobs_list", {"limit": 2}))
            assert [item["id"] for item in jobs_first["items"]] == [last_job, last_job - 1]
            assert jobs_first["next_cursor"]
            jobs_next = result_json(
                await session.call_tool(
                    "jobs_list", {"limit": 2, "cursor": jobs_first["next_cursor"]}
                )
            )
            assert [item["id"] for item in jobs_next["items"]] == [first_job]
            job_detail = await session.call_tool("jobs_get", {"job_id": first_job})
            assert job_detail.is_error is False
            assert result_json(job_detail)["type"] == "agent_update"
            assert "events" in result_json(job_detail)
            job_missing = await session.call_tool("jobs_get", {"job_id": 9999})
            job_missing_payload = result_json(job_missing)
            assert job_missing_payload["code"] == "not_found"
            assert job_missing_payload["details"] == {"entity": "job", "id": 9999}

            incidents_first = result_json(
                await session.call_tool("incidents_list", {"limit": 2})
            )
            assert len(incidents_first["items"]) == 2
            assert incidents_first["next_cursor"]
            incidents_next = result_json(
                await session.call_tool(
                    "incidents_list",
                    {"limit": 2, "cursor": incidents_first["next_cursor"]},
                )
            )
            assert len(incidents_next["items"]) == 1
            assert "next_cursor" not in incidents_next
            filtered = result_json(
                await session.call_tool(
                    "incidents_list", {"status": "resolved", "limit": 10}
                )
            )
            assert filtered["items"] == []
            bad_filter = await session.call_tool(
                "incidents_list", {"status": "unknown"}
            )
            assert result_json(bad_filter)["code"] == "validation_failed"
            forbidden = await session.call_tool(
                "incidents_ack", {"incident_id": first_incident}
            )
            assert result_json(forbidden)["code"] == "forbidden"
        async with get_session_factory()() as db:
            incident = await db.get(Incident, first_incident)
            assert incident is not None and incident.status == "open"
        assert await fetch_events("mcp.incidents_ack") == []
        async with mcp_session(app, writer) as session:
            acked = await session.call_tool("incidents_ack", {"incident_id": first_incident})
            assert acked.is_error is False, result_json(acked)
            assert result_json(acked)["status"] == "ack"
            resolved = await session.call_tool(
                "incidents_resolve", {"incident_id": first_incident}
            )
            assert resolved.is_error is False, result_json(resolved)
            assert result_json(resolved)["status"] == "resolved"
            closed = await session.call_tool(
                "incidents_ack", {"incident_id": first_incident}
            )
            assert result_json(closed)["code"] == "incident_resolved"
            missing_incident = await session.call_tool(
                "incidents_resolve", {"incident_id": 9999}
            )
            missing_payload = result_json(missing_incident)
            assert missing_payload["code"] == "not_found"
            assert missing_payload["details"] == {"entity": "incident", "id": 9999}
        async with get_session_factory()() as db:
            incident = await db.get(Incident, first_incident)
            assert incident is not None and incident.status == "resolved"
        ack_events = await fetch_events("mcp.incidents_ack")
        assert any(event.actor == f"agent:{writer_key_id}" for event in ack_events)
        resolve_events = await fetch_events("mcp.incidents_resolve")
        ok_resolves = [
            event for event in resolve_events if (event.payload_json or {}).get("result_code") == "ok"
        ]
        assert len(ok_resolves) == 1
        assert ok_resolves[0].actor == f"agent:{writer_key_id}"


async def test_metrics_tools_and_not_found(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        server_id = await seed_server("metrics-node")
        client_id = await seed_client("metrics-client")
        now = utcnow()
        async with get_session_factory()() as db:
            db.add(
                MetricsBucket(
                    server_id=server_id,
                    client_id=None,
                    bucket_ts=now - timedelta(minutes=5),
                    up_bytes=100,
                    down_bytes=200,
                    conns=2,
                )
            )
            db.add(
                MetricsBucket(
                    server_id=server_id,
                    client_id=client_id,
                    bucket_ts=now - timedelta(minutes=5),
                    up_bytes=10,
                    down_bytes=20,
                    conns=1,
                )
            )
            await db.commit()
        token = await create_key("metrics-reader", ["metrics:read"])
        async with mcp_session(app, token) as session:
            traffic_server = await session.call_tool(
                "metrics_traffic", {"group_by": "server", "range_name": "24h"}
            )
            assert traffic_server.is_error is False, result_json(traffic_server)
            traffic_payload = result_json(traffic_server)
            assert traffic_payload["group_by"] == "server"
            server_series = next(
                item for item in traffic_payload["series"] if item["server_id"] == server_id
            )
            assert sum(point["up_bytes"] for point in server_series["points"]) == 100
            assert sum(point["down_bytes"] for point in server_series["points"]) == 200
            traffic_client = await session.call_tool(
                "metrics_traffic", {"group_by": "client", "range_name": "7d"}
            )
            assert traffic_client.is_error is False
            client_series = next(
                item
                for item in result_json(traffic_client)["series"]
                if item["client_id"] == client_id
            )
            assert client_series["name"] == "metrics-client"
            assert sum(point["up_bytes"] for point in client_series["points"]) == 10

            node = await session.call_tool("metrics_node", {"server_id": server_id})
            assert node.is_error is False, result_json(node)
            node_payload = result_json(node)
            assert node_payload["server_id"] == server_id
            assert node_payload["total_bytes"] == 300
            assert node_payload["clients"] == [
                {"client_id": client_id, "up_bytes": 10, "down_bytes": 20}
            ]
            client_metrics = await session.call_tool(
                "metrics_client", {"client_id": client_id, "range_name": "30d"}
            )
            assert client_metrics.is_error is False, result_json(client_metrics)
            client_payload = result_json(client_metrics)
            assert client_payload["name"] == "metrics-client"
            assert client_payload["total_bytes"] == 30

            node_missing = await session.call_tool("metrics_node", {"server_id": 999})
            node_missing_payload = result_json(node_missing)
            assert node_missing_payload["code"] == "not_found"
            assert node_missing_payload["details"] == {"entity": "server", "id": 999}
            client_missing = await session.call_tool("metrics_client", {"client_id": 999})
            client_missing_payload = result_json(client_missing)
            assert client_missing_payload["code"] == "not_found"
            assert client_missing_payload["details"] == {"entity": "client", "id": 999}
            validation = await session.call_tool("metrics_traffic", {"group_by": "bad"})
            assert result_json(validation)["code"] == "validation_failed"


async def test_auth_password_change_and_sessions(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        async def seed_sessions() -> int:
            async with get_session_factory()() as db:
                user = await db.scalar(select(User).order_by(User.id))
                assert user is not None
                for index in range(3):
                    db.add(
                        AuthSession(
                            user_id=user.id,
                            token_hash=f"hash-{index}",
                            csrf_token=f"csrf-{index}",
                            expires_at=utcnow() + timedelta(days=1),
                            ip="203.0.113.1",
                            user_agent="pytest",
                        )
                    )
                await db.commit()
                return user.id

        user_id = await seed_sessions()
        reader = await create_key("auth-reader", ["auth:read"])
        writer = await create_key("auth-writer", ["auth:write"])
        writer_key_id = int(writer.split("_", 2)[1])
        async with mcp_session(app, reader) as session:
            forbidden = await session.call_tool(
                "auth_password_change",
                {
                    "current_password": ADMIN_PASSWORD,
                    "new_password": "new-password-12345",
                    "confirm": True,
                },
            )
            assert result_json(forbidden)["code"] == "forbidden"
            assert result_json(forbidden)["details"]["required_scope"] == "auth:write"
            sessions = result_json(await session.call_tool("auth_sessions_list", {"limit": 2}))
            assert len(sessions["items"]) == 2
            assert sessions["next_cursor"]
            assert all(item["current"] is False for item in sessions["items"])
            sessions_next = result_json(
                await session.call_tool(
                    "auth_sessions_list",
                    {"limit": 2, "cursor": sessions["next_cursor"]},
                )
            )
            assert len(sessions_next["items"]) == 1
            assert "next_cursor" not in sessions_next
        async with mcp_session(app, writer) as session:
            no_confirm = await session.call_tool(
                "auth_password_change",
                {
                    "current_password": ADMIN_PASSWORD,
                    "new_password": "new-password-12345",
                },
            )
            assert result_json(no_confirm)["code"] == "confirmation_required"
            wrong = await session.call_tool(
                "auth_password_change",
                {
                    "current_password": "wrong-password",
                    "new_password": "new-password-12345",
                    "confirm": True,
                },
            )
            assert result_json(wrong)["code"] == "invalid_current_password"
            weak = await session.call_tool(
                "auth_password_change",
                {
                    "current_password": ADMIN_PASSWORD,
                    "new_password": "short",
                    "confirm": True,
                },
            )
            assert result_json(weak)["code"] == "weak_password"
            validation = await session.call_tool("auth_password_change", {"confirm": True})
            assert result_json(validation)["code"] == "validation_failed"
            changed = await session.call_tool(
                "auth_password_change",
                {
                    "current_password": ADMIN_PASSWORD,
                    "new_password": "new-password-12345",
                    "confirm": True,
                },
            )
            assert changed.is_error is False, result_json(changed)
            changed_payload = result_json(changed)
            assert changed_payload["changed"] is True
            assert changed_payload["relogin_required"] is True
        async with get_session_factory()() as db:
            user = await db.get(User, user_id)
            assert user is not None
            assert verify_password("new-password-12345", user.password_hash)
            assert not verify_password(ADMIN_PASSWORD, user.password_hash)
            sessions = (
                await db.scalars(select(AuthSession).where(AuthSession.user_id == user_id))
            ).all()
            assert len(sessions) == 3
            assert all(row.revoked_at is not None for row in sessions)
        events = await fetch_events("mcp.auth_password_change")
        ok_events = [event for event in events if (event.payload_json or {}).get("result_code") == "ok"]
        assert len(ok_events) == 1
        audit = ok_events[0]
        assert audit.actor == f"agent:{writer_key_id}"
        assert audit.payload_json["arguments"]["current_password"] == "***"
        assert audit.payload_json["arguments"]["new_password"] == "***"
        audit_json = json.dumps(audit.payload_json, ensure_ascii=False)
        assert ADMIN_PASSWORD not in audit_json
        assert "new-password-12345" not in audit_json
        changed_events = await fetch_events("password_changed")
        assert changed_events
        assert changed_events[-1].actor == f"agent:{writer_key_id}"


async def test_aux_tool_catalog_scopes() -> None:
    from app.mcp.tools import build_default_registry

    registry = build_default_registry()
    expected = {
        "tunnels_list": ("tunnels:read", False, False),
        "cf_tunnels_settings_get": ("cloudflare:read", False, False),
        "cf_tunnels_settings_update": ("cloudflare:write", False, False),
        "cf_tunnels_settings_check": ("cloudflare:write", False, False),
        "cf_tunnels_ports": ("cloudflare:read", False, False),
        "cf_tunnels_probe": ("cloudflare:write", False, False),
        "cf_tunnels_list": ("cloudflare:read", False, False),
        "cf_tunnels_create": ("cloudflare:write", False, True),
        "cf_tunnels_get": ("cloudflare:read", False, False),
        "cf_tunnels_actions": ("cloudflare:write", False, False),
        "cf_tunnels_check": ("cloudflare:write", False, False),
        "cf_tunnels_delete": ("cloudflare:danger", True, False),
        "cf_tunnels_cleanup": ("cloudflare:danger", True, False),
        "cf_tunnels_operations": ("cloudflare:read", False, False),
        "cf_tunnels_connector_command": ("cloudflare:danger", True, False),
        "cf_tunnels_connectors_list": ("cloudflare:read", False, False),
        "cf_tunnels_connectors_add": ("cloudflare:write", False, False),
        "cf_tunnels_connectors_remove": ("cloudflare:danger", True, False),
        "clients_list": ("clients:read", False, False),
        "clients_get": ("clients:read", False, False),
        "clients_create": ("clients:write", False, True),
        "clients_update": ("clients:write", False, False),
        "clients_delete": ("clients:danger", True, False),
        "clients_link": ("clients:read", False, False),
        "clients_connection": ("clients:read", False, False),
        "clients_qr": ("clients:read", False, False),
        "clients_profile": ("clients:read", False, False),
        "clients_stats": ("clients:read", False, False),
        "backup_info": ("backup:read", False, False),
        "backup_export": ("backup:danger", True, False),
        "backup_import": ("backup:danger", True, False),
        "metrics_overview": ("metrics:read", False, False),
        "metrics_traffic": ("metrics:read", False, False),
        "metrics_node": ("metrics:read", False, False),
        "metrics_client": ("metrics:read", False, False),
        "health_get": ("health:read", False, False),
        "incidents_list": ("incidents:read", False, False),
        "incidents_ack": ("incidents:write", False, False),
        "incidents_resolve": ("incidents:write", False, False),
        "events_list": ("events:read", False, False),
        "jobs_list": ("jobs:read", False, False),
        "jobs_get": ("jobs:read", False, False),
        "settings_get": ("settings:read", False, False),
        "auth_password_change": ("auth:write", True, False),
        "auth_sessions_list": ("auth:read", False, False),
    }
    for name, (scope, dangerous, idempotent) in expected.items():
        tool = registry.get(name)
        assert tool is not None, name
        assert tool.scope == scope, name
        assert tool.dangerous is dangerous, name
        assert tool.idempotent is idempotent, name
