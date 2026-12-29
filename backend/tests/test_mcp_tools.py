from __future__ import annotations

import json
from typing import Any

from pydantic import Field
from sqlalchemy import func, select

from app.api.errors import ApiError
from app.core.db import get_session_factory
from app.mcp.keys import create_key
from app.mcp.pagination import paginate_sequence
from app.mcp.registry import (
    ConfirmedArguments,
    CreateArguments,
    ListArguments,
    McpToolRegistry,
    ToolArguments,
    ToolDefinition,
)
from app.mcp.tools import events as events_tools
from app.models.mcp import McpIdempotency
from app.models.ops import Event
from app.models.servers import Server
from tests.mcp_support import mcp_session, result_json, running_app


class GroupCreateArgs(CreateArguments):
    name: str = Field(description="Имя группы")
    ssh_password: str | None = Field(default=None, description="SSH-пароль для проверки маскирования")


class GroupDeleteArgs(ConfirmedArguments):
    group_id: int = Field(description="Идентификатор группы")


class GroupGetArgs(ToolArguments):
    group_id: int = Field(description="Идентификатор группы")


class ItemsListArgs(ListArguments):
    pass


class SecretsProbeArgs(ToolArguments):
    pass


class BoomArgs(ToolArguments):
    pass


def make_fake_registry() -> McpToolRegistry:
    registry = McpToolRegistry()
    events_tools.register(registry)

    async def groups_create(ctx: Any, args: GroupCreateArgs) -> dict:
        ctx.db.add(
            Event(
                kind="fake_group_created",
                actor="test",
                payload_json={"name": args.name},
            )
        )
        await ctx.db.flush()
        return {"id": 1, "name": args.name, "agent_token": "agent-secret-value"}

    async def groups_delete(ctx: Any, args: GroupDeleteArgs) -> dict:
        ctx.db.add(
            Event(
                kind="fake_group_deleted",
                actor="test",
                payload_json={"group_id": args.group_id},
            )
        )
        await ctx.db.flush()
        return {"deleted": True, "group_id": args.group_id}

    async def groups_get(ctx: Any, args: GroupGetArgs) -> dict:
        if args.group_id != 1:
            raise ApiError(
                "not_found",
                "Группа не найдена",
                404,
                details={"entity": "group", "id": args.group_id},
            )
        return {"id": 1, "name": "main"}

    async def items_list(ctx: Any, args: ItemsListArgs) -> dict:
        items = [{"id": index, "name": f"item-{index}"} for index in range(1, 6)]
        return paginate_sequence(items, limit=args.limit, cursor=args.cursor)

    async def secrets_probe(ctx: Any, args: SecretsProbeArgs) -> dict:
        return {
            "public": "visible",
            "password": "hunter2",
            "ssh_private_key": (
                "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nSECRETDATA\n"
                "-----END " + "OPENSSH PRIVATE KEY-----"
            ),
            "reality_private_key": "reality-secret",
            "agent_token": "agent-secret",
            "connector_token": "cf-connector-secret",
            "key_hash": "a" * 64,
            "leaked_key": "mcp_123_verysecret",
            "sub_token": "sub-visible",
            "nested": {"api_token": "cf-api-secret", "list": [{"secret": "nested-secret"}]},
        }

    async def boom(ctx: Any, args: BoomArgs) -> dict:
        raise RuntimeError("hidden-traceback-detail")

    registry.register(
        ToolDefinition(
            name="groups_create",
            description="Создаёт группу",
            args_model=GroupCreateArgs,
            scope="groups:write",
            handler=groups_create,
            idempotent=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="groups_delete",
            description="Удаляет группу",
            args_model=GroupDeleteArgs,
            scope="groups:danger",
            handler=groups_delete,
            dangerous=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="groups_get",
            description="Возвращает группу",
            args_model=GroupGetArgs,
            scope="groups:read",
            handler=groups_get,
        )
    )
    registry.register(
        ToolDefinition(
            name="items_list",
            description="Возвращает элементы",
            args_model=ItemsListArgs,
            scope="servers:read",
            handler=items_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="secrets_probe",
            description="Возвращает тестовые секреты",
            args_model=SecretsProbeArgs,
            scope="settings:read",
            handler=secrets_probe,
        )
    )
    registry.register(
        ToolDefinition(
            name="boom",
            description="Падает с ошибкой",
            args_model=BoomArgs,
            scope="metrics:read",
            handler=boom,
        )
    )
    return registry


async def fetch_events(kind: str) -> list[Event]:
    async with get_session_factory()() as db:
        return list(
            (await db.scalars(select(Event).where(Event.kind == kind).order_by(Event.id))).all()
        )


async def test_capabilities_lists_available_and_hidden(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        token = await create_key("reader", ["servers:read"])
        async with mcp_session(app, token) as session:
            tools = await session.list_tools()
            assert [tool.name for tool in tools.tools] == [
                "capabilities",
                "servers_diagnostics",
                "servers_get",
                "servers_list",
                "servers_preflight",
            ]
            result = await session.call_tool("capabilities", {})
            assert result.is_error is False
            payload = result_json(result)
            assert [item["name"] for item in payload["available"]] == [
                "capabilities",
                "servers_diagnostics",
                "servers_get",
                "servers_list",
                "servers_preflight",
            ]
            hidden = {item["name"]: item for item in payload["hidden"]}
            assert hidden["metrics_overview"]["required_scope"] == "metrics:read"
            assert hidden["metrics_overview"]["reason"] == "Недостающий scope: metrics:read"
            assert hidden["events_list"]["required_scope"] == "events:read"


async def test_real_read_tools(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        async with get_session_factory()() as db:
            db.add(Server(name="node-1", host="203.0.113.10"))
            await db.commit()
        token = await create_key("reader", ["*:read"])
        async with mcp_session(app, token) as session:
            servers_result = await session.call_tool("servers_list", {"limit": 10})
            assert servers_result.is_error is False
            servers_payload = result_json(servers_result)
            assert [item["name"] for item in servers_payload["items"]] == ["node-1"]
            assert "next_cursor" not in servers_payload
            metrics_result = await session.call_tool("metrics_overview", {})
            assert metrics_result.is_error is False
            metrics_payload = result_json(metrics_result)
            assert metrics_payload["nodes"]["total"] == 1
            events_result = await session.call_tool("events_list", {"limit": 10})
            assert events_result.is_error is False
            event_items = result_json(events_result)["items"]
            assert event_items
            assert event_items[0]["kind"] == "admin_bootstrapped"


async def test_scope_denial_has_no_side_effects(tmp_path) -> None:
    async with running_app(tmp_path, registry=make_fake_registry()) as (app, settings):
        token = await create_key("reader", ["groups:read"])
        async with mcp_session(app, token) as session:
            result = await session.call_tool("groups_create", {"name": "blocked"})
            assert result.is_error is True
            payload = result_json(result)
            assert payload["code"] == "forbidden"
            assert payload["details"]["required_scope"] == "groups:write"
            assert "groups:write" in payload["message"]
        assert await fetch_events("fake_group_created") == []
        assert await fetch_events("mcp.groups_create") == []


async def test_validation_failed_details(tmp_path) -> None:
    async with running_app(tmp_path, registry=make_fake_registry()) as (app, settings):
        token = await create_key("writer", ["groups:write"])
        async with mcp_session(app, token) as session:
            missing = await session.call_tool("groups_create", {})
            assert missing.is_error is True
            missing_payload = result_json(missing)
            assert missing_payload["code"] == "validation_failed"
            assert missing_payload["message"] == "Некорректные аргументы инструмента"
            fields = {item["field"]: item["message"] for item in missing_payload["details"]["fields"]}
            assert fields["name"] == "Обязательное поле"
            extra = await session.call_tool("groups_create", {"name": "x", "unknown": 1})
            extra_payload = result_json(extra)
            assert extra_payload["code"] == "validation_failed"
            extra_fields = {
                item["field"]: item["message"] for item in extra_payload["details"]["fields"]
            }
            assert extra_fields["unknown"] == "Неизвестное поле"
        assert await fetch_events("fake_group_created") == []


async def test_confirmation_required_and_danger_scope(tmp_path) -> None:
    async with running_app(tmp_path, registry=make_fake_registry()) as (app, settings):
        writer_token = await create_key("writer", ["groups:write"])
        danger_token = await create_key("danger", ["groups:danger"])
        danger_key_id = int(danger_token.split("_", 2)[1])
        async with mcp_session(app, writer_token) as session:
            forbidden = await session.call_tool(
                "groups_delete", {"group_id": 1, "confirm": True}
            )
            assert result_json(forbidden)["code"] == "forbidden"
        async with mcp_session(app, danger_token) as session:
            no_confirm = await session.call_tool("groups_delete", {"group_id": 1})
            payload = result_json(no_confirm)
            assert payload["code"] == "confirmation_required"
            assert await fetch_events("fake_group_deleted") == []
            confirmed = await session.call_tool("groups_delete", {"group_id": 1, "confirm": True})
            assert confirmed.is_error is False
            assert result_json(confirmed)["deleted"] is True
        deleted_events = await fetch_events("fake_group_deleted")
        assert len(deleted_events) == 1
        audit_events = await fetch_events("mcp.groups_delete")
        assert len(audit_events) == 1
        audit = audit_events[0]
        assert audit.actor == f"agent:{danger_key_id}"
        assert audit.payload_json is not None
        assert audit.payload_json["arguments"]["group_id"] == 1
        assert audit.payload_json["result_code"] == "ok"


async def test_idempotency_and_audit_masking(tmp_path) -> None:
    async with running_app(tmp_path, registry=make_fake_registry()) as (app, settings):
        token = await create_key("writer", ["groups:write"])
        key_id = int(token.split("_", 2)[1])
        arguments = {
            "name": "group-one",
            "idempotency_key": "idem-1",
            "ssh_password": "super-secret-password",
        }
        async with mcp_session(app, token) as session:
            first = await session.call_tool("groups_create", arguments)
            second = await session.call_tool("groups_create", arguments)
            assert first.is_error is False
            assert second.is_error is False
            first_payload = result_json(first)
            assert result_json(second) == first_payload
            assert first_payload["agent_token"] == "***"
            serialized_result = json.dumps(first_payload, ensure_ascii=False)
            assert "agent-secret-value" not in serialized_result
            conflict = await session.call_tool(
                "groups_create",
                {
                    "name": "group-two",
                    "idempotency_key": "idem-1",
                    "ssh_password": "super-secret-password",
                },
            )
            assert result_json(conflict)["code"] == "idempotency_conflict"
        created_events = await fetch_events("fake_group_created")
        assert len(created_events) == 1
        audit_events = await fetch_events("mcp.groups_create")
        assert len(audit_events) == 1
        audit = audit_events[0]
        assert audit.actor == f"agent:{key_id}"
        assert audit.payload_json is not None
        assert audit.payload_json["arguments"]["ssh_password"] == "***"
        assert audit.payload_json["result"]["agent_token"] == "***"
        assert audit.payload_json["result_code"] == "ok"
        serialized_audit = json.dumps(audit.payload_json, ensure_ascii=False)
        assert "super-secret-password" not in serialized_audit
        assert "agent-secret-value" not in serialized_audit
        async with get_session_factory()() as db:
            idempotency_rows = int(
                await db.scalar(select(func.count(McpIdempotency.id))) or 0
            )
        assert idempotency_rows == 1


async def test_not_found_error(tmp_path) -> None:
    async with running_app(tmp_path, registry=make_fake_registry()) as (app, settings):
        token = await create_key("reader", ["groups:read"])
        async with mcp_session(app, token) as session:
            result = await session.call_tool("groups_get", {"group_id": 999})
            assert result.is_error is True
            payload = result_json(result)
            assert payload["code"] == "not_found"
            assert payload["message"] == "Группа не найдена"
            assert payload["details"] == {"entity": "group", "id": 999}
            unknown = await session.call_tool("does_not_exist", {})
            unknown_payload = result_json(unknown)
            assert unknown_payload["code"] == "not_found"
            assert unknown_payload["details"]["tool"] == "does_not_exist"


async def test_pagination_cursor(tmp_path) -> None:
    async with running_app(tmp_path, registry=make_fake_registry()) as (app, settings):
        token = await create_key("reader", ["servers:read"])
        async with mcp_session(app, token) as session:
            first = result_json(await session.call_tool("items_list", {"limit": 2}))
            assert [item["id"] for item in first["items"]] == [1, 2]
            assert first["next_cursor"]
            second = result_json(
                await session.call_tool(
                    "items_list", {"limit": 2, "cursor": first["next_cursor"]}
                )
            )
            assert [item["id"] for item in second["items"]] == [3, 4]
            third = result_json(
                await session.call_tool(
                    "items_list", {"limit": 2, "cursor": second["next_cursor"]}
                )
            )
            assert [item["id"] for item in third["items"]] == [5]
            assert "next_cursor" not in third
            invalid = await session.call_tool("items_list", {"limit": 2, "cursor": "%%%invalid"})
            assert result_json(invalid)["code"] == "validation_failed"


async def test_secrets_masked_in_responses(tmp_path) -> None:
    async with running_app(tmp_path, registry=make_fake_registry()) as (app, settings):
        token = await create_key("settings-reader", ["settings:read"])
        async with mcp_session(app, token) as session:
            result = await session.call_tool("secrets_probe", {})
            assert result.is_error is False
            payload = result_json(result)
            assert payload["public"] == "visible"
            assert payload["sub_token"] == "sub-visible"
            text = json.dumps(payload, ensure_ascii=False)
            content_text = result.content[0].text
            secrets = [
                "hunter2",
                "SECRETDATA",
                "reality-secret",
                "agent-secret",
                "cf-connector-secret",
                "a" * 64,
                "mcp_123_verysecret",
                "cf-api-secret",
                "nested-secret",
            ]
            for secret in secrets:
                assert secret not in text
                assert secret not in content_text
            assert payload["password"] == "***"
            assert payload["nested"]["api_token"] == "***"


async def test_events_list_returns_mcp_audit(tmp_path) -> None:
    async with running_app(tmp_path, registry=make_fake_registry()) as (app, settings):
        token = await create_key("agent", ["groups:write", "events:read"])
        key_id = int(token.split("_", 2)[1])
        async with mcp_session(app, token) as session:
            created = await session.call_tool("groups_create", {"name": "audited"})
            assert created.is_error is False
            events_result = await session.call_tool(
                "events_list", {"kind": "mcp.groups_create", "limit": 10}
            )
            assert events_result.is_error is False
            items = result_json(events_result)["items"]
            assert len(items) == 1
            event = items[0]
            assert event["kind"] == "mcp.groups_create"
            assert event["actor"] == f"agent:{key_id}"
            assert event["payload"]["arguments"]["name"] == "audited"
            assert event["payload"]["result_code"] == "ok"


async def test_unexpected_handler_error_hides_traceback(tmp_path) -> None:
    async with running_app(tmp_path, registry=make_fake_registry()) as (app, settings):
        token = await create_key("metrics-reader", ["metrics:read"])
        async with mcp_session(app, token) as session:
            result = await session.call_tool("boom", {})
            assert result.is_error is True
            payload = result_json(result)
            assert payload["code"] == "internal_error"
            text = result.content[0].text
            assert "hidden-traceback-detail" not in text
            assert "Traceback" not in text
