from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from app.core.db import get_session_factory
from app.core.security import new_uuid
from app.mcp.keys import create_key
from app.models.ops import Event, Job
from app.models.routing import (
    Client,
    Exit,
    RoutingProfile,
    RoutingRevision,
    SettingsGroup,
    SiteRule,
)
from app.models.servers import Server, ServerConfig, ServerSecret
from app.services.reality import generate_x25519, new_short_id
from tests.mcp_support import mcp_session, result_json, running_app


async def add_server(
    app: Any,
    name: str,
    *,
    host: str | None = None,
    roles: str = "entry",
    status: str = "online",
    region: str = "sg",
) -> tuple[int, str]:
    box = app.state.secret_box
    private_key, public_key = generate_x25519()
    async with get_session_factory()() as db:
        server = Server(
            name=name,
            host=host or "203.0.113.10",
            roles=roles,
            status=status,
            region=region,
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


async def add_exit(
    app: Any,
    label: str,
    *,
    kind: str = "external",
    host: str = "198.51.100.20",
    port: int = 3128,
    protocol: str = "http",
    health: str = "up",
    enabled: bool = True,
    server_id: int | None = None,
    username: str | None = "user",
    password: str | None = "proxy-secret",
    expected_exit_ip: str | None = None,
    budget: int | None = None,
) -> int:
    box = app.state.secret_box
    credentials: dict[str, str] = {}
    if username:
        credentials["username"] = username
    if password:
        credentials["password"] = password
    secret_enc = box.encrypt(json.dumps(credentials)) if credentials else None
    async with get_session_factory()() as db:
        exit_row = Exit(
            kind=kind,
            server_id=server_id,
            label=label,
            region="US",
            endpoint_host=host,
            endpoint_port=port,
            protocol=protocol,
            secret_enc=secret_enc,
            expected_exit_ip=expected_exit_ip,
            bandwidth_budget_bytes=budget,
            enabled=enabled,
            health=health,
        )
        db.add(exit_row)
        await db.commit()
        return exit_row.id


async def add_site(
    app: Any,
    name: str,
    *,
    values: list[str] | None = None,
    exit_ids: list[int] | None = None,
    group_id: int | None = None,
    position: int = 0,
) -> int:
    async with get_session_factory()() as db:
        rule = SiteRule(
            name=name,
            match_type="domain",
            values_json=values or ["claude.ai"],
            allowed_exit_ids_json=exit_ids or [],
            group_id=group_id,
            enabled=True,
            position=position,
        )
        db.add(rule)
        await db.commit()
        return rule.id


async def add_group(
    app: Any,
    name: str,
    *,
    exit_ids: list[int] | None = None,
    server_ids: list[int] | None = None,
    entry_server_id: int | None = None,
    enabled: bool = True,
) -> int:
    async with get_session_factory()() as db:
        group = SettingsGroup(
            name=name,
            description=None,
            color="#6366f1",
            tags_json=[],
            server_ids_json=server_ids or [],
            entry_server_id=entry_server_id,
            exit_ids_json=exit_ids or [],
            enabled=enabled,
        )
        db.add(group)
        await db.commit()
        return group.id


async def add_client(app: Any, name: str, *, group_id: int | None = None) -> int:
    async with get_session_factory()() as db:
        client = Client(
            name=name,
            uuid=new_uuid(),
            email_tag=f"{name}@vpn",
            sub_token=new_uuid(),
            group_id=group_id,
            enabled=True,
        )
        db.add(client)
        await db.commit()
        return client.id


async def set_profile(app: Any, *, exit_ids: list[int], enabled: bool = True) -> None:
    async with get_session_factory()() as db:
        profile = await db.get(RoutingProfile, 1)
        if profile is None:
            profile = RoutingProfile(id=1, default_exit_ids_json=[], enabled=False)
            db.add(profile)
        profile.default_exit_ids_json = exit_ids
        profile.enabled = enabled
        await db.commit()


async def add_revision(app: Any, server_id: int | None = None) -> int:
    async with get_session_factory()() as db:
        revision = RoutingRevision(status="pending", profile_json={}, config_hashes_json={})
        db.add(revision)
        await db.flush()
        if server_id is not None:
            db.add(
                ServerConfig(
                    server_id=server_id,
                    revision_id=revision.id,
                    config_json={
                        "inbounds": [
                            {
                                "tag": "vless-in",
                                "privateKey": "reality-private-sentinel",
                            }
                        ],
                        "outbounds": [],
                    },
                    sha256="0" * 64,
                )
            )
        await db.commit()
        return revision.id


async def fetch_events(kind: str) -> list[Event]:
    async with get_session_factory()() as db:
        rows = await db.scalars(select(Event).where(Event.kind == kind).order_by(Event.id))
        return list(rows.all())


async def fetch_jobs() -> list[Job]:
    async with get_session_factory()() as db:
        rows = await db.scalars(select(Job).order_by(Job.id))
        return list(rows.all())


async def server_row(server_id: int) -> Server | None:
    async with get_session_factory()() as db:
        return await db.get(Server, server_id)


async def exit_row(exit_id: int) -> Exit | None:
    async with get_session_factory()() as db:
        return await db.get(Exit, exit_id)


async def group_row(group_id: int) -> SettingsGroup | None:
    async with get_session_factory()() as db:
        return await db.get(SettingsGroup, group_id)


async def client_row(client_id: int) -> Client | None:
    async with get_session_factory()() as db:
        return await db.get(Client, client_id)


async def profile_row() -> RoutingProfile | None:
    async with get_session_factory()() as db:
        return await db.get(RoutingProfile, 1)


async def make_key(scopes: list[str], name: str = "agent") -> tuple[str, int]:
    token = await create_key(name, scopes)
    return token, int(token.split("_", 2)[1])


async def ok(session: Any, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    result = await session.call_tool(tool, arguments or {})
    assert result.is_error is False, result_json(result)
    return result_json(result)


async def error(session: Any, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    result = await session.call_tool(tool, arguments or {})
    assert result.is_error is True, result_json(result)
    return result_json(result)


def silence_runner(monkeypatch: Any) -> None:
    monkeypatch.setattr("app.services.runner.JobRunner.start", lambda self, job_id: None)


async def test_servers_read_tools_and_pagination(tmp_path, monkeypatch) -> None:
    async with running_app(tmp_path) as (app, settings):
        first_id, first_private_key = await add_server(
            app, "node-1", host="203.0.113.10", roles="entry", status="online"
        )
        second_id, _ = await add_server(
            app, "node-2", host="203.0.113.11", roles="exit", status="online"
        )
        third_id, _ = await add_server(
            app, "node-3", host="203.0.113.12", roles="exit", status="offline"
        )
        async with get_session_factory()() as db:
            db.add(
                Event(
                    kind="agent_diagnose",
                    actor=f"server:{first_id}",
                    payload_json={"report": {"disk": "ok"}},
                )
            )
            await db.commit()
        captured: list[dict[str, Any]] = []

        async def fake_preflight(**kwargs: Any) -> dict[str, Any]:
            captured.append(kwargs)
            return {"ok": True, "os": "Linux", "arch": "x86_64", "sudo": True}

        monkeypatch.setattr("app.services.servers.ssh_preflight", fake_preflight)
        token, _ = await make_key(["servers:read"], "servers-reader")
        async with mcp_session(app, token) as session:
            page = await ok(session, "servers_list", {"limit": 2})
            assert [item["id"] for item in page["items"]] == [first_id, second_id]
            assert page["next_cursor"]
            rest = await ok(
                session, "servers_list", {"limit": 2, "cursor": page["next_cursor"]}
            )
            assert [item["id"] for item in rest["items"]] == [third_id]
            assert "next_cursor" not in rest
            filtered = await ok(session, "servers_list", {"roles": "exit"})
            assert [item["id"] for item in filtered["items"]] == [second_id, third_id]
            offline = await ok(session, "servers_list", {"status": "offline"})
            assert [item["id"] for item in offline["items"]] == [third_id]
            invalid_cursor = await error(
                session, "servers_list", {"limit": 2, "cursor": "%%%bad"}
            )
            assert invalid_cursor["code"] == "validation_failed"

            detail = await ok(session, "servers_get", {"server_id": first_id})
            assert detail["name"] == "node-1"
            assert detail["reality"]["public_key"]
            assert "reinstall" in detail["actions"]
            assert first_private_key not in json.dumps(detail, ensure_ascii=False)
            assert "secret_enc" not in json.dumps(detail, ensure_ascii=False)
            missing = await error(session, "servers_get", {"server_id": 9999})
            assert missing["code"] == "not_found"
            assert missing["message"] == "Сервер не найден"
            assert missing["details"] == {"entity": "server", "id": 9999}
            invalid = await error(session, "servers_get", {"server_id": "abc"})
            assert invalid["code"] == "validation_failed"

            diagnostics = await ok(session, "servers_diagnostics", {"server_id": first_id})
            assert diagnostics["server_id"] == first_id
            assert diagnostics["status"] == "online"
            assert diagnostics["report"] == {"disk": "ok"}
            missing_diag = await error(session, "servers_diagnostics", {"server_id": 9999})
            assert missing_diag["code"] == "not_found"

            preflight = await ok(
                session,
                "servers_preflight",
                {
                    "host": "203.0.113.50",
                    "port": 2222,
                    "user": "root",
                    "auth_type": "password",
                    "password": "plain-preflight-secret",
                },
            )
            assert preflight["ok"] is True
            assert captured[0]["host"] == "203.0.113.50"
            assert captured[0]["password"] == "plain-preflight-secret"
            assert "plain-preflight-secret" not in json.dumps(preflight, ensure_ascii=False)
            missing_password = await error(
                session, "servers_preflight", {"host": "203.0.113.50", "auth_type": "password"}
            )
            assert missing_password["code"] == "missing_password"
            empty_host = await error(session, "servers_preflight", {"host": ""})
            assert empty_host["code"] == "validation_failed"


async def test_servers_mutations_idempotency_and_audit(tmp_path, monkeypatch) -> None:
    silence_runner(monkeypatch)
    async with running_app(tmp_path) as (app, settings):
        write_token, write_key_id = await make_key(["servers:write"], "servers-writer")
        danger_token, danger_key_id = await make_key(["servers:danger"], "servers-danger")
        read_token, _ = await make_key(["servers:read"], "servers-reader")
        create_args = {
            "name": "node-new",
            "host": "203.0.113.20",
            "roles": "exit",
            "region": "nl",
            "ssh_port": 2222,
            "ssh_user": "ubuntu",
            "auth_type": "password",
            "password": "top-secret-ssh-password",
            "idempotency_key": "srv-1",
        }
        async with mcp_session(app, write_token) as session:
            created = await ok(session, "servers_create", create_args)
            assert created["server_id"] > 0
            assert created["job_id"] > 0
            assert created["status"] == "new"
            assert "не означает" in created["note"]
            assert "top-secret-ssh-password" not in json.dumps(created, ensure_ascii=False)
            repeated = await ok(session, "servers_create", create_args)
            assert repeated == created
            conflict = await error(session, "servers_create", {**create_args, "name": "node-other"})
            assert conflict["code"] == "idempotency_conflict"
            second = await ok(
                session,
                "servers_create",
                {
                    "name": "node-key",
                    "host": "203.0.113.21",
                    "auth_type": "key",
                    "private_key": "test-ssh-key-placeholder",
                    "idempotency_key": "srv-2",
                },
            )
            assert second["server_id"] != created["server_id"]
            updated = await ok(
                session,
                "servers_update",
                {"server_id": created["server_id"], "preferred_variant": "xhttp"},
            )
            assert updated["preferred_variant"] == "xhttp"
            bad_variant = await error(
                session,
                "servers_update",
                {"server_id": created["server_id"], "preferred_variant": "invalid"},
            )
            assert bad_variant["code"] == "invalid_variant"
            missing_update = await error(
                session,
                "servers_update",
                {"server_id": 9999, "preferred_variant": "xhttp"},
            )
            assert missing_update["code"] == "not_found"
            assert missing_update["details"] == {"entity": "server", "id": 9999}

            jobs_before = len(await fetch_jobs())
            action = await ok(
                session,
                "servers_actions",
                {"server_id": created["server_id"], "action": "diagnose"},
            )
            assert action["job_id"] > 0
            assert "не означает" in action["note"]
            jobs_after_diagnose = await fetch_jobs()
            assert len(jobs_after_diagnose) == jobs_before + 1
            assert jobs_after_diagnose[-1].type == "diagnose"
            no_confirm = await error(
                session,
                "servers_actions",
                {"server_id": created["server_id"], "action": "reinstall"},
            )
            assert no_confirm["code"] == "confirmation_required"
            assert len(await fetch_jobs()) == len(jobs_after_diagnose)
            reinstall = await ok(
                session,
                "servers_actions",
                {"server_id": created["server_id"], "action": "reinstall", "confirm": True},
            )
            assert reinstall["job_id"] > 0
            jobs = await fetch_jobs()
            assert jobs[-1].type == "reinstall"
            bad_action = await error(
                session,
                "servers_actions",
                {"server_id": created["server_id"], "action": "drop"},
            )
            assert bad_action["code"] == "validation_failed"
            missing_action = await error(
                session,
                "servers_actions",
                {"server_id": 9999, "action": "diagnose"},
            )
            assert missing_action["code"] == "not_found"

        async with mcp_session(app, read_token) as session:
            forbidden = await error(
                session,
                "servers_create",
                {
                    "name": "node-forbidden",
                    "host": "203.0.113.22",
                    "password": "x",
                },
            )
            assert forbidden["code"] == "forbidden"
            assert forbidden["details"]["required_scope"] == "servers:write"
            forbidden_delete = await error(
                session,
                "servers_delete",
                {"server_id": created["server_id"], "confirm": True},
            )
            assert forbidden_delete["code"] == "forbidden"
            assert forbidden_delete["details"]["required_scope"] == "servers:danger"

        assert await server_row(created["server_id"]) is not None
        row = await server_row(created["server_id"])
        assert row is not None
        assert row.host == "203.0.113.20"
        assert row.ssh_port == 2222
        assert row.auth_type == "password"
        assert app.state.secret_box.decrypt(row.secret_enc) == "top-secret-ssh-password"
        assert row.preferred_variant == "xhttp"
        key_row = await server_row(second["server_id"])
        assert key_row is not None
        assert app.state.secret_box.decrypt(key_row.secret_enc) == "test-ssh-key-placeholder"
        async with get_session_factory()() as db:
            server_count = len((await db.scalars(select(Server))).all())
            secret_count = len((await db.scalars(select(ServerSecret))).all())
        assert server_count == 2
        assert secret_count == 2
        create_events = await fetch_events("mcp.servers_create")
        assert len(create_events) == 2
        assert create_events[0].actor == f"agent:{write_key_id}"
        assert create_events[0].payload_json["arguments"]["password"] == "***"
        assert create_events[0].payload_json["result_code"] == "ok"
        serialized = json.dumps([event.payload_json for event in create_events], ensure_ascii=False)
        assert "top-secret-ssh-password" not in serialized
        assert "test-ssh-key-placeholder" not in serialized
        assert create_events[1].payload_json["arguments"]["private_key"] == "***"
        update_events = await fetch_events("mcp.servers_update")
        assert len(update_events) == 3
        assert update_events[1].payload_json["result_code"] == "invalid_variant"
        assert (await fetch_events("mcp.servers_update"))[0].actor == f"agent:{write_key_id}"
        assert len(await fetch_events("mcp.servers_actions")) == 4
        assert await fetch_events("mcp.servers_delete") == []

        async with mcp_session(app, danger_token) as session:
            no_confirm_delete = await error(
                session, "servers_delete", {"server_id": created["server_id"]}
            )
            assert no_confirm_delete["code"] == "confirmation_required"
            assert await server_row(created["server_id"]) is not None
            assert await fetch_events("mcp.servers_delete") == []
            deleted = await ok(
                session, "servers_delete", {"server_id": created["server_id"], "confirm": True}
            )
            assert deleted["status"] == "delete_pending"
            assert "не означает" in deleted["note"]
            assert (await server_row(created["server_id"])).status == "delete_pending"
            assert (await fetch_jobs())[-1].type == "uninstall"
            forced = await ok(
                session,
                "servers_delete",
                {"server_id": second["server_id"], "confirm": True, "force": True},
            )
            assert forced == {"deleted": True, "force": True}
            assert await server_row(second["server_id"]) is None
            missing = await error(
                session, "servers_delete", {"server_id": 9999, "confirm": True}
            )
            assert missing["code"] == "not_found"
        delete_events = await fetch_events("mcp.servers_delete")
        assert len(delete_events) == 3
        assert delete_events[0].actor == f"agent:{danger_key_id}"
        assert delete_events[0].payload_json["arguments"]["server_id"] == created["server_id"]


async def test_exits_tools_and_scopes(tmp_path, monkeypatch) -> None:
    async with running_app(tmp_path) as (app, settings):
        exit_server_id, _ = await add_server(app, "node-exit", roles="exit")
        first_exit = await add_exit(app, "seed-a")
        second_exit = await add_exit(app, "seed-b")
        third_exit = await add_exit(app, "seed-c")
        await add_site(app, "Claude", exit_ids=[first_exit])
        write_token, write_key_id = await make_key(["exits:write"], "exits-writer")
        danger_token, danger_key_id = await make_key(["exits:danger"], "exits-danger")
        read_token, _ = await make_key(["exits:read"], "exits-reader")

        async def fake_probe(exit_obj: Any, timeout: float = 8.0) -> tuple[str, int, str]:
            return "up", 33, "tcp connect ok"

        monkeypatch.setattr("app.services.exits.probe_exit", fake_probe)

        create_args = {
            "kind": "external",
            "label": "us-1",
            "endpoint_host": "198.51.100.20",
            "endpoint_port": 3128,
            "protocol": "http",
            "username": "proxy-user",
            "password": "proxy-secret-password",
            "region": "US",
            "expected_exit_ip": "198.51.100.20",
            "bandwidth_budget_bytes": 1000,
            "idempotency_key": "exit-1",
        }
        async with mcp_session(app, write_token) as session:
            listed = await ok(session, "exits_list", {"limit": 2})
            assert [item["id"] for item in listed["items"]] == [first_exit, second_exit]
            assert listed["next_cursor"]
            assert listed["items"][0]["used_by_sites"] == ["Claude"]
            tail = await ok(session, "exits_list", {"limit": 2, "cursor": listed["next_cursor"]})
            assert [item["id"] for item in tail["items"]] == [third_exit]
            created = await ok(session, "exits_create", create_args)
            assert created["label"] == "us-1"
            assert created["protocol"] == "http"
            assert created["health"] == "unknown"
            assert created["used_bytes"] == 0
            assert "proxy-secret-password" not in json.dumps(created, ensure_ascii=False)
            assert "secret_enc" not in json.dumps(created, ensure_ascii=False)
            repeated = await ok(session, "exits_create", create_args)
            assert repeated == created
            conflict = await error(session, "exits_create", {**create_args, "label": "us-2"})
            assert conflict["code"] == "idempotency_conflict"
            node = await ok(
                session,
                "exits_create",
                {"kind": "node", "label": "node-1", "server_id": exit_server_id},
            )
            assert node["kind"] == "node"
            assert node["protocol"] == "vless_reality"
            assert node["endpoint_host"] == "203.0.113.10"
            assert node["endpoint_port"] == 18443
            invalid_node = await error(
                session,
                "exits_create",
                {"kind": "node", "label": "node-bad", "server_id": 9999},
            )
            assert invalid_node["code"] == "invalid_server"
            missing_label = await error(session, "exits_create", {"endpoint_host": "198.51.100.20"})
            assert missing_label["code"] == "validation_failed"

            updated = await ok(
                session,
                "exits_update",
                {
                    "exit_id": created["id"],
                    "label": "us-1b",
                    "endpoint_port": 3129,
                    "enabled": False,
                    "region": "",
                    "password": "new-proxy-secret",
                    "bandwidth_budget_bytes": 500,
                },
            )
            assert updated["label"] == "us-1b"
            assert updated["enabled"] is False
            assert updated["region"] is None
            assert updated["endpoint_port"] == 3129
            assert updated["bandwidth_budget_bytes"] == 500
            assert "new-proxy-secret" not in json.dumps(updated, ensure_ascii=False)
            missing_update = await error(
                session, "exits_update", {"exit_id": 9999, "enabled": True}
            )
            assert missing_update["code"] == "not_found"
            assert missing_update["details"] == {"entity": "exit", "id": 9999}

            checked = await ok(session, "exits_check", {"exit_id": created["id"]})
            assert checked["health"] == "up"
            assert checked["last_delay_ms"] == 33
            assert checked["detail"] == "tcp connect ok"
            missing_check = await error(session, "exits_check", {"exit_id": 9999})
            assert missing_check["code"] == "not_found"

        async with mcp_session(app, read_token) as session:
            forbidden_create = await error(
                session,
                "exits_create",
                {"kind": "node", "label": "node-forbidden", "server_id": exit_server_id},
            )
            assert forbidden_create["code"] == "forbidden"
            assert forbidden_create["details"]["required_scope"] == "exits:write"
            forbidden_check = await error(session, "exits_check", {"exit_id": first_exit})
            assert forbidden_check["code"] == "forbidden"
            forbidden_delete = await error(
                session, "exits_delete", {"exit_id": first_exit, "confirm": True}
            )
            assert forbidden_delete["code"] == "forbidden"
            assert forbidden_delete["details"]["required_scope"] == "exits:danger"

        created_row = await exit_row(created["id"])
        assert created_row is not None
        assert created_row.label == "us-1b"
        assert created_row.enabled is False
        assert created_row.health == "up"
        assert created_row.last_delay_ms == 33
        credentials = json.loads(app.state.secret_box.decrypt(created_row.secret_enc))
        assert credentials["password"] == "new-proxy-secret"
        async with get_session_factory()() as db:
            exit_rows = list((await db.scalars(select(Exit))).all())
        assert len(exit_rows) == 5
        create_events = await fetch_events("mcp.exits_create")
        assert len(create_events) == 3
        assert create_events[0].actor == f"agent:{write_key_id}"
        assert create_events[0].payload_json["arguments"]["password"] == "***"
        serialized = json.dumps([event.payload_json for event in create_events], ensure_ascii=False)
        assert "proxy-secret-password" not in serialized
        update_events = await fetch_events("mcp.exits_update")
        assert len(update_events) == 2
        assert update_events[0].payload_json["arguments"]["password"] == "***"
        update_serialized = json.dumps(update_events[0].payload_json, ensure_ascii=False)
        assert "new-proxy-secret" not in update_serialized
        assert (await fetch_events("mcp.exits_check"))[0].actor == f"agent:{write_key_id}"
        assert await fetch_events("mcp.exits_delete") == []

        async with mcp_session(app, danger_token) as session:
            no_confirm = await error(session, "exits_delete", {"exit_id": second_exit})
            assert no_confirm["code"] == "confirmation_required"
            assert await exit_row(second_exit) is not None
            assert await fetch_events("mcp.exits_delete") == []
            in_use = await error(
                session, "exits_delete", {"exit_id": first_exit, "confirm": True}
            )
            assert in_use["code"] == "exit_in_use"
            assert await exit_row(first_exit) is not None
            deleted = await ok(
                session, "exits_delete", {"exit_id": second_exit, "confirm": True}
            )
            assert deleted == {"deleted": True, "exit_id": second_exit}
            assert await exit_row(second_exit) is None
            missing = await error(
                session, "exits_delete", {"exit_id": 9999, "confirm": True}
            )
            assert missing["code"] == "not_found"
        delete_events = await fetch_events("mcp.exits_delete")
        assert len(delete_events) == 3
        assert delete_events[0].payload_json["result_code"] == "exit_in_use"
        assert delete_events[1].payload_json["result_code"] == "ok"
        assert delete_events[1].actor == f"agent:{danger_key_id}"


async def test_groups_tools_idempotency_and_delete(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        entry_id, _ = await add_server(app, "node-entry", roles="entry")
        exit_server_id, _ = await add_server(app, "node-exit", roles="exit")
        exit_id = await add_exit(app, "group-exit")
        client_id = await add_client(app, "member")
        write_token, write_key_id = await make_key(["groups:write"], "groups-writer")
        danger_token, danger_key_id = await make_key(["groups:danger"], "groups-danger")
        read_token, _ = await make_key(["groups:read"], "groups-reader")
        create_args = {
            "name": "Группа-1",
            "description": "NL -> US",
            "tags": ["vip"],
            "color": "#abcdef",
            "server_ids": [entry_id, exit_server_id],
            "exit_ids": [exit_id],
            "client_ids": [client_id],
            "idempotency_key": "grp-1",
        }
        async with mcp_session(app, write_token) as session:
            created = await ok(session, "groups_create", create_args)
            assert created["name"] == "Группа-1"
            assert created["tags"] == ["vip"]
            assert created["exit_ids"] == [exit_id]
            assert [member["id"] for member in created["clients"]] == [client_id]
            assert created["entry_server_id"] == entry_id
            repeated = await ok(session, "groups_create", create_args)
            assert repeated == created
            conflict = await error(
                session, "groups_create", {**create_args, "name": "Группа-other"}
            )
            assert conflict["code"] == "idempotency_conflict"
            missing_name = await error(session, "groups_create", {})
            assert missing_name["code"] == "validation_failed"
            bad_color = await error(session, "groups_create", {"name": "bad", "color": "red"})
            assert bad_color["code"] == "invalid_color"

            second_group = await add_group(app, "Группа-2", exit_ids=[exit_id])
            third_group = await add_group(app, "Группа-3", exit_ids=[exit_id])
            listed = await ok(session, "groups_list", {"limit": 2})
            assert [item["id"] for item in listed["items"]] == [created["id"], second_group]
            assert listed["next_cursor"]
            tail = await ok(session, "groups_list", {"limit": 2, "cursor": listed["next_cursor"]})
            assert [item["id"] for item in tail["items"]] == [third_group]
            assert "next_cursor" not in tail
            fetched = await ok(session, "groups_get", {"group_id": created["id"]})
            assert fetched["name"] == "Группа-1"
            missing = await error(session, "groups_get", {"group_id": 9999})
            assert missing["code"] == "not_found"
            assert missing["details"] == {"entity": "group", "id": 9999}
            updated = await ok(
                session,
                "groups_update",
                {
                    "group_id": created["id"],
                    "name": "Группа-2b",
                    "description": "",
                    "tags": ["vip", "nl"],
                    "client_ids": [],
                    "enabled": False,
                },
            )
            assert updated["name"] == "Группа-2b"
            assert updated["description"] is None
            assert updated["tags"] == ["vip", "nl"]
            assert updated["clients"] == []
            assert updated["enabled"] is False
            missing_update = await error(
                session, "groups_update", {"group_id": 9999, "name": "x"}
            )
            assert missing_update["code"] == "not_found"

        async with mcp_session(app, read_token) as session:
            forbidden = await error(session, "groups_create", {"name": "blocked"})
            assert forbidden["code"] == "forbidden"
            assert forbidden["details"]["required_scope"] == "groups:write"
            forbidden_delete = await error(
                session, "groups_delete", {"group_id": second_group, "confirm": True}
            )
            assert forbidden_delete["code"] == "forbidden"
            assert forbidden_delete["details"]["required_scope"] == "groups:danger"

        group_row_value = await group_row(created["id"])
        assert group_row_value is not None
        assert group_row_value.name == "Группа-2b"
        assert group_row_value.enabled is False
        member = await client_row(client_id)
        assert member is not None
        assert member.group_id is None
        async with get_session_factory()() as db:
            groups_total = len((await db.scalars(select(SettingsGroup))).all())
        assert groups_total == 3
        create_events = await fetch_events("mcp.groups_create")
        assert len(create_events) == 2
        assert create_events[0].actor == f"agent:{write_key_id}"
        assert create_events[0].payload_json["arguments"]["name"] == "Группа-1"
        assert create_events[0].payload_json["result_code"] == "ok"
        assert len(await fetch_events("mcp.groups_update")) == 2
        assert await fetch_events("mcp.groups_delete") == []

        async with mcp_session(app, danger_token) as session:
            await add_client(app, "detach-me", group_id=second_group)
            site_id = await add_site(app, "Group site", exit_ids=[exit_id], group_id=second_group)
            no_confirm = await error(session, "groups_delete", {"group_id": second_group})
            assert no_confirm["code"] == "confirmation_required"
            assert await group_row(second_group) is not None
            assert await fetch_events("mcp.groups_delete") == []
            deleted = await ok(
                session, "groups_delete", {"group_id": second_group, "confirm": True}
            )
            assert deleted == {"deleted": True, "group_id": second_group}
            assert await group_row(second_group) is None
            detached = await client_row(client_id)
            assert detached is not None
            async with get_session_factory()() as db:
                site = await db.get(SiteRule, site_id)
                remaining_groups = len((await db.scalars(select(SettingsGroup))).all())
                detach_row = await db.scalar(select(Client).where(Client.name == "detach-me"))
            assert site is None
            assert remaining_groups == 2
            assert detach_row is not None
            assert detach_row.group_id is None
            missing_delete = await error(
                session, "groups_delete", {"group_id": 9999, "confirm": True}
            )
            assert missing_delete["code"] == "not_found"
        delete_events = await fetch_events("mcp.groups_delete")
        assert len(delete_events) == 2
        assert delete_events[0].actor == f"agent:{danger_key_id}"


async def test_sites_tools_presets_pagination_and_in_use(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        first_exit = await add_exit(app, "site-exit-1")
        second_exit = await add_exit(app, "site-exit-2")
        group_id = await add_group(app, "site-group", exit_ids=[first_exit])
        first_rule = await add_site(app, "seed-1", exit_ids=[first_exit], position=10)
        second_rule = await add_site(
            app, "seed-2", exit_ids=[first_exit], group_id=group_id, position=20
        )
        third_rule = await add_site(app, "seed-3", exit_ids=[first_exit], position=30)
        write_token, write_key_id = await make_key(["sites:write"], "sites-writer")
        danger_token, danger_key_id = await make_key(
            ["sites:danger", "exits:danger"], "sites-danger"
        )
        read_token, _ = await make_key(["sites:read"], "sites-reader")
        async with mcp_session(app, read_token) as session:
            presets = await ok(session, "sites_presets", {"limit": 3})
            assert [item["key"] for item in presets["items"]] == ["anthropic", "custom", "github"]
            assert presets["next_cursor"]
            page_two = await ok(
                session, "sites_presets", {"limit": 3, "cursor": presets["next_cursor"]}
            )
            assert [item["key"] for item in page_two["items"]] == ["google", "meta", "openai"]
            page_three = await ok(
                session, "sites_presets", {"limit": 3, "cursor": page_two["next_cursor"]}
            )
            assert [item["key"] for item in page_three["items"]] == ["telegram", "youtube"]
            assert "next_cursor" not in page_three
            bad_cursor = await error(session, "sites_presets", {"cursor": "%%%bad"})
            assert bad_cursor["code"] == "validation_failed"
            listed = await ok(session, "sites_list", {"limit": 2})
            assert [item["id"] for item in listed["items"]] == [first_rule, second_rule]
            assert listed["next_cursor"]
            tail = await ok(session, "sites_list", {"limit": 2, "cursor": listed["next_cursor"]})
            assert [item["id"] for item in tail["items"]] == [third_rule]
            filtered = await ok(session, "sites_list", {"group_id": group_id})
            assert [item["id"] for item in filtered["items"]] == [second_rule]
            assert filtered["items"][0]["group_name"] == "site-group"

        create_args = {
            "preset_key": "anthropic",
            "allowed_exit_ids": [first_exit],
            "idempotency_key": "site-1",
        }
        async with mcp_session(app, write_token) as session:
            created = await ok(session, "sites_create", create_args)
            assert created["name"] == "Anthropic (Claude)"
            assert "claude.ai" in created["values"]
            assert created["allowed_exit_ids"] == [first_exit]
            repeated = await ok(session, "sites_create", create_args)
            assert repeated == created
            conflict = await error(
                session, "sites_create", {**create_args, "preset_key": "openai"}
            )
            assert conflict["code"] == "idempotency_conflict"
            missing = await error(session, "sites_create", {"allowed_exit_ids": [first_exit]})
            assert missing["code"] == "empty_values"
            extra = await error(
                session,
                "sites_create",
                {"preset_key": "anthropic", "allowed_exit_ids": [first_exit], "unknown": 1},
            )
            assert extra["code"] == "validation_failed"
            bad_type = await error(
                session,
                "sites_create",
                {"preset_key": "anthropic", "allowed_exit_ids": "not-a-list"},
            )
            assert bad_type["code"] == "validation_failed"
            ru_rule = await error(
                session,
                "sites_create",
                {
                    "name": "bad",
                    "match_type": "domain",
                    "values": ["example.ru"],
                    "allowed_exit_ids": [first_exit],
                },
            )
            assert ru_rule["code"] == "ru_direct_locked"
            empty_allowlist = await error(
                session, "sites_create", {"preset_key": "anthropic"}
            )
            assert empty_allowlist["code"] == "empty_allowlist"
            grouped = await ok(
                session,
                "sites_create",
                {
                    "name": "Claude group",
                    "match_type": "domain",
                    "values": ["claude.ai"],
                    "allowed_exit_ids": [second_exit],
                    "group_id": group_id,
                },
            )
            assert grouped["group_id"] == group_id
            assert grouped["group_name"] == "site-group"

            updated = await ok(
                session,
                "sites_update",
                {
                    "rule_id": created["id"],
                    "name": "Anthropic 2",
                    "match_type": "domain",
                    "values": ["claude.ai", "api.anthropic.com"],
                    "allowed_exit_ids": [second_exit],
                    "group_id": None,
                    "enabled": False,
                    "position": 50,
                },
            )
            assert updated["name"] == "Anthropic 2"
            assert updated["values"] == ["claude.ai", "api.anthropic.com"]
            assert updated["allowed_exit_ids"] == [second_exit]
            assert updated["group_id"] is None
            assert updated["enabled"] is False
            assert updated["position"] == 50
            missing_update = await error(
                session, "sites_update", {"rule_id": 9999, "name": "x"}
            )
            assert missing_update["code"] == "not_found"
            assert missing_update["details"] == {"entity": "site", "id": 9999}
            unknown_group = await error(
                session, "sites_update", {"rule_id": created["id"], "group_id": 9999}
            )
            assert unknown_group["code"] == "not_found"
            assert unknown_group["details"]["entity"] == "group"

        async with mcp_session(app, read_token) as session:
            forbidden = await error(
                session,
                "sites_create",
                {"preset_key": "openai", "allowed_exit_ids": [first_exit]},
            )
            assert forbidden["code"] == "forbidden"
            assert forbidden["details"]["required_scope"] == "sites:write"
            forbidden_delete = await error(
                session, "sites_delete", {"rule_id": first_rule, "confirm": True}
            )
            assert forbidden_delete["code"] == "forbidden"
            assert forbidden_delete["details"]["required_scope"] == "sites:danger"

        async with get_session_factory()() as db:
            rule_row = await db.get(SiteRule, created["id"])
            rules_total = len((await db.scalars(select(SiteRule))).all())
        assert rule_row is not None
        assert rule_row.name == "Anthropic 2"
        assert rule_row.values_json == ["claude.ai", "api.anthropic.com"]
        assert rule_row.allowed_exit_ids_json == [second_exit]
        assert rule_row.group_id is None
        assert rule_row.enabled is False
        assert rule_row.position == 50
        assert rules_total == 5
        create_events = await fetch_events("mcp.sites_create")
        assert len(create_events) == 5
        assert create_events[0].actor == f"agent:{write_key_id}"
        assert create_events[0].payload_json["result_code"] == "ok"
        assert len(await fetch_events("mcp.sites_update")) == 3
        assert await fetch_events("mcp.sites_delete") == []

        async with mcp_session(app, danger_token) as session:
            no_confirm = await error(session, "sites_delete", {"rule_id": first_rule})
            assert no_confirm["code"] == "confirmation_required"
            async with get_session_factory()() as db:
                assert await db.get(SiteRule, first_rule) is not None
            assert await fetch_events("mcp.sites_delete") == []
            deleted = await ok(
                session, "sites_delete", {"rule_id": first_rule, "confirm": True}
            )
            assert deleted == {"deleted": True, "rule_id": first_rule}
            in_use = await error(
                session, "exits_delete", {"exit_id": first_exit, "confirm": True}
            )
            assert in_use["code"] == "exit_in_use"
            assert await exit_row(first_exit) is not None
            missing_delete = await error(
                session, "sites_delete", {"rule_id": 9999, "confirm": True}
            )
            assert missing_delete["code"] == "not_found"
        delete_events = await fetch_events("mcp.sites_delete")
        assert len(delete_events) == 2
        assert delete_events[0].actor == f"agent:{danger_key_id}"


async def test_routing_tools_profile_check_apply_and_revisions(tmp_path, monkeypatch) -> None:
    silence_runner(monkeypatch)
    async with running_app(tmp_path) as (app, settings):
        entry_id, entry_private_key = await add_server(app, "node-entry", roles="entry")
        exit_id = await add_exit(app, "routing-exit")
        group_id = await add_group(app, "routing-group", exit_ids=[exit_id])
        client_id = await add_client(app, "routing-client", group_id=group_id)
        await add_site(app, "Claude", exit_ids=[exit_id])
        await set_profile(app, exit_ids=[exit_id], enabled=True)
        first_revision = await add_revision(app, server_id=entry_id)
        second_revision = await add_revision(app)
        write_token, write_key_id = await make_key(["routing:write"], "routing-writer")
        read_token, _ = await make_key(["routing:read"], "routing-reader")

        async with mcp_session(app, write_token) as session:
            profile = await ok(session, "routing_profile_get", {})
            assert profile["enabled"] is True
            assert profile["default_exit_ids"] == [exit_id]
            assert profile["issues"] == []
            assert profile["ready"] is True
            assert profile["exits"][0]["id"] == exit_id
            invalid_update = await error(
                session,
                "routing_profile_update",
                {"enabled": True, "default_exit_ids": []},
            )
            assert invalid_update["code"] == "routing_not_ready"
            assert invalid_update["details"]["issues"]
            after_invalid = await profile_row()
            assert after_invalid is not None
            assert after_invalid.default_exit_ids_json == [exit_id]
            assert after_invalid.enabled is True
            updated = await ok(
                session,
                "routing_profile_update",
                {"enabled": True, "default_exit_ids": [exit_id]},
            )
            assert updated["enabled"] is True
            assert updated["default_exit_ids"] == [exit_id]
            assert updated["issues"] == []
            bad_update = await error(
                session,
                "routing_profile_update",
                {"default_exit_ids": ["not-an-int"]},
            )
            assert bad_update["code"] == "validation_failed"

            site_check = await ok(session, "routing_check", {"domain": "claude.ai"})
            assert site_check["kind"] == "site_rule"
            assert site_check["exit_ids"] == [exit_id]
            assert site_check["geodata"] == "heuristic"
            default_check = await ok(session, "routing_check", {"domain": "example.com"})
            assert default_check["kind"] == "default"
            ru_check = await ok(session, "routing_check", {"domain": "yandex.ru"})
            assert ru_check["kind"] == "ru_direct"
            group_check = await ok(
                session,
                "routing_check",
                {"domain": "example.com", "client_id": client_id},
            )
            assert group_check["kind"] == "group"
            assert group_check["exit_ids"] == [exit_id]
            assert group_check["client_id"] == client_id
            assert group_check["client_name"] == "routing-client"
            missing_client = await error(
                session, "routing_check", {"domain": "example.com", "client_id": 9999}
            )
            assert missing_client["code"] == "not_found"
            assert missing_client["details"] == {"entity": "client", "id": 9999}
            missing_domain = await error(session, "routing_check", {})
            assert missing_domain["code"] == "validation_failed"

            applied = await ok(session, "routing_apply", {})
            assert applied["revision_id"] > second_revision
            assert applied["job_id"] > 0
            assert entry_id in applied["servers"]
            assert "не означает" in applied["note"]
            async with get_session_factory()() as db:
                revision_row = await db.get(RoutingRevision, applied["revision_id"])
                job_row = await db.get(Job, applied["job_id"])
            assert revision_row is not None
            assert revision_row.status == "pending"
            assert job_row is not None
            assert job_row.type == "apply"
            assert job_row.payload_json["revision_id"] == applied["revision_id"]

            detail = await ok(
                session, "routing_revision_get", {"revision_id": applied["revision_id"]}
            )
            serialized_detail = json.dumps(detail, ensure_ascii=False)
            assert entry_private_key not in serialized_detail
            assert "proxy-secret" not in serialized_detail
            assert '"privateKey": "***"' in serialized_detail
            assert detail["status"] == "pending"

        async with mcp_session(app, read_token) as session:
            listed = await ok(session, "routing_revisions_list", {"limit": 2})
            assert [item["id"] for item in listed["items"]] == [first_revision, second_revision]
            assert listed["next_cursor"]
            tail = await ok(
                session,
                "routing_revisions_list",
                {"limit": 2, "cursor": listed["next_cursor"]},
            )
            assert [item["id"] for item in tail["items"]] == [applied["revision_id"]]
            assert "next_cursor" not in tail
            sentinel = await ok(session, "routing_revision_get", {"revision_id": first_revision})
            assert sentinel["configs"]["1"]["inbounds"][0]["privateKey"] == "***"
            assert "reality-private-sentinel" not in json.dumps(sentinel, ensure_ascii=False)
            async with get_session_factory()() as db:
                config_row = await db.scalar(
                    select(ServerConfig).where(ServerConfig.revision_id == first_revision)
                )
            assert config_row is not None
            assert config_row.config_json["inbounds"][0]["privateKey"] == "reality-private-sentinel"
            missing_revision = await error(
                session, "routing_revision_get", {"revision_id": 9999}
            )
            assert missing_revision["code"] == "not_found"
            assert missing_revision["details"] == {"entity": "revision", "id": 9999}
            bad_revision = await error(session, "routing_revision_get", {"revision_id": "abc"})
            assert bad_revision["code"] == "validation_failed"
            apply_events_before = len(await fetch_events("mcp.routing_apply"))
            check_events_before = len(await fetch_events("mcp.routing_check"))
            forbidden_apply = await error(session, "routing_apply", {})
            assert forbidden_apply["code"] == "forbidden"
            assert forbidden_apply["details"]["required_scope"] == "routing:write"
            forbidden_check = await error(session, "routing_check", {"domain": "claude.ai"})
            assert forbidden_check["code"] == "forbidden"
            assert forbidden_check["details"]["required_scope"] == "routing:write"
            async with get_session_factory()() as db:
                revisions_total = len((await db.scalars(select(RoutingRevision))).all())
            assert revisions_total == 3
            assert len(await fetch_events("mcp.routing_apply")) == apply_events_before
            assert len(await fetch_events("mcp.routing_check")) == check_events_before

        async with get_session_factory()() as db:
            revisions_total = len((await db.scalars(select(RoutingRevision))).all())
        assert revisions_total == 3
        apply_events = await fetch_events("mcp.routing_apply")
        assert len(apply_events) == 1
        assert apply_events[0].actor == f"agent:{write_key_id}"
        assert apply_events[0].payload_json["result_code"] == "ok"
        check_events = await fetch_events("mcp.routing_check")
        assert len(check_events) == 5
        assert check_events[0].actor == f"agent:{write_key_id}"
        profile_events = await fetch_events("mcp.routing_profile_update")
        assert len(profile_events) == 2
        assert profile_events[0].payload_json["result_code"] == "routing_not_ready"
        assert profile_events[1].payload_json["result_code"] == "ok"


async def test_core_tools_registered_for_wildcard_key(tmp_path) -> None:
    expected = {
        "servers_list",
        "servers_get",
        "servers_create",
        "servers_update",
        "servers_delete",
        "servers_preflight",
        "servers_actions",
        "servers_diagnostics",
        "exits_list",
        "exits_create",
        "exits_update",
        "exits_delete",
        "exits_check",
        "groups_list",
        "groups_get",
        "groups_create",
        "groups_update",
        "groups_delete",
        "sites_presets",
        "sites_list",
        "sites_create",
        "sites_update",
        "sites_delete",
        "routing_profile_get",
        "routing_profile_update",
        "routing_check",
        "routing_apply",
        "routing_revisions_list",
        "routing_revision_get",
    }
    async with running_app(tmp_path) as (app, settings):
        token, key_id = await make_key(["*:*"], "core-admin")
        async with mcp_session(app, token) as session:
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            assert expected <= names
            payload = await ok(session, "capabilities", {})
            available = {item["name"] for item in payload["available"]}
            assert expected <= available
            assert payload["key"]["id"] == key_id
