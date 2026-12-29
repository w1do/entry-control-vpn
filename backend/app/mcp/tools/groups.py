from __future__ import annotations

from pydantic import Field

from app.mcp.pagination import paginate_sequence
from app.mcp.registry import (
    ConfirmedArguments,
    CreateArguments,
    ListArguments,
    McpToolRegistry,
    ToolArguments,
    ToolContext,
    ToolDefinition,
)
from app.mcp.tools._helpers import drop_none, with_not_found
from app.services import groups as groups_service


class GroupsListArgs(ListArguments):
    pass


class GroupsGetArgs(ToolArguments):
    group_id: int = Field(description="Идентификатор группы настроек")


class GroupsCreateArgs(CreateArguments):
    name: str = Field(min_length=1, max_length=128, description="Название группы")
    description: str | None = Field(default=None, description="Описание группы")
    color: str | None = Field(default=None, description="Цвет группы, hex-код вида #6366f1")
    tags: list[str] | None = Field(default=None, description="Теги группы")
    server_ids: list[int] | None = Field(
        default=None,
        description="Идентификаторы серверов группы",
    )
    entry_server_id: int | None = Field(
        default=None,
        description="Entry-сервер группы; если не указан, выбирается первый entry из server_ids",
    )
    exit_ids: list[int] | None = Field(
        default=None,
        description="Выходы группы; если не указаны, берутся node-выходы серверов группы",
    )
    client_ids: list[int] | None = Field(
        default=None,
        description="Клиенты, которых нужно добавить в группу",
    )
    enabled: bool = Field(default=True, description="Включена ли группа")


class GroupsUpdateArgs(ToolArguments):
    group_id: int = Field(description="Идентификатор группы настроек")
    name: str | None = Field(default=None, max_length=128, description="Новое название группы")
    description: str | None = Field(default=None, description="Новое описание группы")
    color: str | None = Field(default=None, description="Новый цвет группы, hex-код вида #6366f1")
    tags: list[str] | None = Field(default=None, description="Новые теги группы")
    server_ids: list[int] | None = Field(default=None, description="Новый состав серверов группы")
    entry_server_id: int | None = Field(
        default=None,
        description="Новый entry-сервер группы; null очищает выбор",
    )
    exit_ids: list[int] | None = Field(default=None, description="Новый состав выходов группы")
    client_ids: list[int] | None = Field(default=None, description="Новый состав клиентов группы")
    enabled: bool | None = Field(default=None, description="Включить или отключить группу")


class GroupsDeleteArgs(ConfirmedArguments):
    group_id: int = Field(description="Идентификатор группы настроек")


def register(registry: McpToolRegistry) -> None:
    async def groups_list(ctx: ToolContext, args: GroupsListArgs) -> dict:
        items = await groups_service.list_groups(ctx.db)
        return paginate_sequence(items, limit=args.limit, cursor=args.cursor)

    async def groups_get(ctx: ToolContext, args: GroupsGetArgs) -> dict:
        return await with_not_found(groups_service.get_group(ctx.db, args.group_id), args.group_id)

    async def groups_create(ctx: ToolContext, args: GroupsCreateArgs) -> dict:
        payload = args.model_dump(mode="json", exclude_unset=True, exclude_none=True)
        payload.pop("idempotency_key", None)
        return await groups_service.create_group(
            ctx.db,
            payload,
            secret_box=ctx.secret_box,
        )

    async def groups_update(ctx: ToolContext, args: GroupsUpdateArgs) -> dict:
        payload = drop_none(
            args.model_dump(mode="json", exclude_unset=True),
            keep_none={"entry_server_id"},
        )
        payload.pop("group_id", None)
        return await with_not_found(
            groups_service.update_group(
                ctx.db,
                args.group_id,
                payload,
                secret_box=ctx.secret_box,
            ),
            args.group_id,
        )

    async def groups_delete(ctx: ToolContext, args: GroupsDeleteArgs) -> dict:
        await with_not_found(
            groups_service.delete_group(ctx.db, args.group_id, secret_box=ctx.secret_box),
            args.group_id,
        )
        return {"deleted": True, "group_id": args.group_id}

    registry.register(
        ToolDefinition(
            name="groups_list",
            description=(
                "Возвращает группы настроек: серверы, entry-узел, выходы, клиентов и теги"
            ),
            args_model=GroupsListArgs,
            scope="groups:read",
            handler=groups_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="groups_get",
            description="Возвращает группу настроек по идентификатору",
            args_model=GroupsGetArgs,
            scope="groups:read",
            handler=groups_get,
        )
    )
    registry.register(
        ToolDefinition(
            name="groups_create",
            description=(
                "Создаёт группу настроек и запускает пересборку маршрутизации; "
                "клиенты из client_ids закрепляются за группой"
            ),
            args_model=GroupsCreateArgs,
            scope="groups:write",
            handler=groups_create,
            idempotent=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="groups_update",
            description=(
                "Изменяет группу настроек: название, теги, серверы, entry, выходы, клиентов или признак включения"
            ),
            args_model=GroupsUpdateArgs,
            scope="groups:write",
            handler=groups_update,
        )
    )
    registry.register(
        ToolDefinition(
            name="groups_delete",
            description=(
                "Удаляет группу настроек, отвязывает клиентов и удаляет её правила сайтов. Требует confirm: true"
            ),
            args_model=GroupsDeleteArgs,
            scope="groups:danger",
            handler=groups_delete,
            dangerous=True,
        )
    )
