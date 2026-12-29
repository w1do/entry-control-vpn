from __future__ import annotations

import asyncio
import json
from typing import Any

from sqlalchemy import select

from app.core.db import get_session_factory
from app.core.security import new_uuid
from app.mcp.keys import create_key
from app.models.ops import Event, Job
from app.models.routing import Client, Exit, RoutingProfile, RoutingRevision
from app.models.servers import Server, ServerSecret
from app.services.reality import generate_x25519, new_short_id
from tests.mcp_support import mcp_session, result_json, running_app


async def seed_entry_server(app: Any) -> tuple[int, str]:
    box = app.state.secret_box
    private_key, public_key = generate_x25519()
    async with get_session_factory()() as db:
        server = Server(
            name="scenario-entry",
            host="203.0.113.10",
            ssh_port=22,
            ssh_user="root",
            auth_type="password",
            secret_enc=box.encrypt("test-ssh-password"),
            roles="entry",
            region="sg",
            status="online",
            base_dir="/root/config/vpn",
        )
        db.add(server)
        await db.flush()
        db.add(
            ServerSecret(
                server_id=server.id,
                reality_private_key_enc=box.encrypt(private_key),
                reality_public_key=public_key,
                short_ids_json=[new_short_id()],
                interconnect_uuid_enc=box.encrypt(new_uuid()),
                real_dest="www.microsoft.com",
                real_sni="www.microsoft.com",
            )
        )
        await db.commit()
        return server.id, private_key


async def seed_exit(app: Any) -> int:
    box = app.state.secret_box
    async with get_session_factory()() as db:
        exit_row = Exit(
            kind="external",
            label="scenario-exit",
            region="US",
            endpoint_host="198.51.100.20",
            endpoint_port=3128,
            protocol="http",
            secret_enc=box.encrypt(
                json.dumps({"username": "scenario-user", "password": "scenario-proxy-password"})
            ),
            enabled=True,
            health="up",
        )
        db.add(exit_row)
        await db.flush()
        profile = await db.get(RoutingProfile, 1)
        if profile is None:
            profile = RoutingProfile(id=1, default_exit_ids_json=[], enabled=False)
            db.add(profile)
        profile.default_exit_ids_json = [exit_row.id]
        profile.enabled = True
        await db.commit()
        return exit_row.id


async def fetch_events(kind: str) -> list[Event]:
    async with get_session_factory()() as db:
        rows = await db.scalars(select(Event).where(Event.kind == kind).order_by(Event.id))
        return list(rows.all())


async def ok(session: Any, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    result = await session.call_tool(tool, arguments or {})
    assert result.is_error is False, result_json(result)
    return result_json(result)


async def test_mcp_agent_end_to_end_scenario(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        server_id, private_key = await seed_entry_server(app)
        exit_id = await seed_exit(app)
        token = await create_key(
            "scenario-agent",
            ["*:read", "clients:write", "routing:write"],
        )
        key_id = int(token.split("_", 2)[1])
        async with mcp_session(app, token) as session:
            overview = await ok(session, "capabilities", {})
            assert overview["key"]["id"] == key_id
            available = {item["name"] for item in overview["available"]}
            assert {
                "capabilities",
                "servers_list",
                "clients_create",
                "clients_connection",
                "routing_apply",
                "jobs_get",
                "routing_revision_get",
            } <= available
            hidden = {item["name"]: item for item in overview["hidden"]}
            assert hidden["clients_delete"]["required_scope"] == "clients:danger"
            assert hidden["clients_delete"]["reason"] == "Недостающий scope: clients:danger"

            servers = await ok(session, "servers_list", {"limit": 10})
            assert [item["id"] for item in servers["items"]] == [server_id]
            assert servers["items"][0]["name"] == "scenario-entry"
            assert "next_cursor" not in servers
            assert private_key not in json.dumps(servers, ensure_ascii=False)

            create_args = {
                "name": "scenario-phone",
                "traffic_limit_bytes": 2048,
                "idempotency_key": "scenario-client-1",
            }
            created = await ok(session, "clients_create", create_args)
            client_id = created["id"]
            assert created["name"] == "scenario-phone"
            assert created["uuid"]
            assert created["sub_token"]
            assert created["traffic_limit_bytes"] == 2048
            repeated = await ok(session, "clients_create", create_args)
            assert repeated == created
            async with get_session_factory()() as db:
                clients_count = len((await db.scalars(select(Client))).all())
            assert clients_count == 1

            applied = await ok(session, "routing_apply", {})
            revision_id = applied["revision_id"]
            job_id = applied["job_id"]
            assert revision_id > 0
            assert job_id > 0
            assert applied["servers"] == [server_id]
            assert str(server_id) in applied["hashes"]
            assert "не означает" in applied["note"]
            async with get_session_factory()() as db:
                revision_row = await db.get(RoutingRevision, revision_id)
                job_row = await db.get(Job, job_id)
            assert revision_row is not None
            assert job_row is not None
            assert job_row.type == "apply"
            assert job_row.payload_json["revision_id"] == revision_id

            job: dict[str, Any] = {}
            for _ in range(100):
                job = await ok(session, "jobs_get", {"job_id": job_id})
                if job["status"] in {"succeeded", "failed"}:
                    break
                await asyncio.sleep(0.02)
            assert job["id"] == job_id
            assert job["type"] == "apply"
            assert job["status"] == "succeeded"
            assert job["result"]["revision_id"] == revision_id
            assert job["events"]

            revision = await ok(
                session, "routing_revision_get", {"revision_id": revision_id}
            )
            assert revision["id"] == revision_id
            assert revision["status"] == "applied"
            assert revision["hashes"][str(server_id)]
            config = revision["configs"][str(server_id)]
            assert config["inbounds"]
            assert private_key not in json.dumps(revision, ensure_ascii=False)

            connection = await ok(
                session, "clients_connection", {"client_id": client_id}
            )
            assert connection["server_id"] == server_id
            assert connection["server_name"] == "scenario-entry"
            assert connection["host"] == "203.0.113.10"
            assert connection["smart"]["subscription_url"].endswith(
                f"/sub/{created['sub_token']}"
            )
            assert connection["default_exits"][0]["id"] == exit_id
            assert connection["variants"]
            assert all(
                variant["url"].startswith("vless://") for variant in connection["variants"]
            )
            connection_text = json.dumps(connection, ensure_ascii=False)
            assert private_key not in connection_text
            assert "scenario-proxy-password" not in connection_text

        create_events = await fetch_events("mcp.clients_create")
        assert len(create_events) == 1
        assert create_events[0].actor == f"agent:{key_id}"
        assert create_events[0].payload_json["result_code"] == "ok"
        assert create_events[0].payload_json["arguments"]["name"] == "scenario-phone"
        apply_events = await fetch_events("mcp.routing_apply")
        assert len(apply_events) == 1
        assert apply_events[0].actor == f"agent:{key_id}"
        assert apply_events[0].payload_json["result_code"] == "ok"
        serialized_audit = json.dumps(
            [event.payload_json for event in create_events + apply_events],
            ensure_ascii=False,
        )
        assert private_key not in serialized_audit
        assert "scenario-proxy-password" not in serialized_audit
