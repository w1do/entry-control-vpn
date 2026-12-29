from __future__ import annotations

from typing import Literal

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
from app.services import exits as exits_service


class ExitsListArgs(ListArguments):
    pass


class ExitsCreateArgs(CreateArguments):
    kind: Literal["node", "external"] = Field(
        default="node",
        description="Тип выхода: node (узел панели) или external (внешний прокси)",
    )
    label: str = Field(
        min_length=1,
        max_length=24,
        description="Метка выхода: строчные латинские буквы, цифры и дефис",
    )
    protocol: Literal["vless_reality", "http", "socks5"] = Field(
        default="vless_reality",
        description="Протокол выхода: vless_reality, http или socks5",
    )
    server_id: int | None = Field(
        default=None,
        description="Сервер с ролью exit для node-выхода",
    )
    endpoint_host: str | None = Field(
        default=None,
        max_length=255,
        description="Хост внешнего прокси",
    )
    endpoint_port: int | None = Field(
        default=None,
        ge=1,
        le=65535,
        description="Порт внешнего прокси",
    )
    username: str | None = Field(default=None, description="Логин внешнего прокси")
    password: str | None = Field(default=None, description="Пароль внешнего прокси")
    region: str | None = Field(default=None, max_length=32, description="Регион выхода")
    expected_exit_ip: str | None = Field(
        default=None,
        max_length=64,
        description="Ожидаемый внешний IP выхода",
    )
    bandwidth_budget_bytes: int | None = Field(
        default=None,
        ge=0,
        description="Бюджет трафика выхода в байтах",
    )


class ExitsUpdateArgs(ToolArguments):
    exit_id: int = Field(description="Идентификатор выхода")
    label: str | None = Field(
        default=None,
        max_length=24,
        description="Новая метка внешнего выхода",
    )
    endpoint_host: str | None = Field(
        default=None,
        max_length=255,
        description="Хост внешнего прокси",
    )
    endpoint_port: int | None = Field(
        default=None,
        ge=1,
        le=65535,
        description="Порт внешнего прокси",
    )
    protocol: Literal["http", "socks5"] | None = Field(
        default=None,
        description="Протокол внешнего выхода: http или socks5",
    )
    enabled: bool | None = Field(default=None, description="Включить или отключить выход")
    region: str | None = Field(default=None, max_length=32, description="Регион выхода")
    expected_exit_ip: str | None = Field(
        default=None,
        max_length=64,
        description="Ожидаемый внешний IP выхода",
    )
    bandwidth_budget_bytes: int | None = Field(
        default=None,
        ge=0,
        description="Бюджет трафика выхода в байтах",
    )
    username: str | None = Field(default=None, description="Логин внешнего прокси")
    password: str | None = Field(default=None, description="Пароль внешнего прокси")


class ExitsDeleteArgs(ConfirmedArguments):
    exit_id: int = Field(description="Идентификатор выхода")


class ExitsCheckArgs(ToolArguments):
    exit_id: int = Field(description="Идентификатор выхода")


def register(registry: McpToolRegistry) -> None:
    async def exits_list(ctx: ToolContext, args: ExitsListArgs) -> dict:
        items = await exits_service.list_exits(ctx.db)
        return paginate_sequence(items, limit=args.limit, cursor=args.cursor)

    async def exits_create(ctx: ToolContext, args: ExitsCreateArgs) -> dict:
        payload = args.model_dump(mode="json", exclude_unset=True, exclude_none=True)
        payload.pop("idempotency_key", None)
        return await exits_service.create_exit(
            ctx.db,
            secret_box=ctx.secret_box,
            payload=payload,
        )

    async def exits_update(ctx: ToolContext, args: ExitsUpdateArgs) -> dict:
        payload = drop_none(
            args.model_dump(mode="json", exclude_unset=True),
            keep_none={"bandwidth_budget_bytes"},
        )
        payload.pop("exit_id", None)
        return await with_not_found(
            exits_service.update_exit(
                ctx.db,
                args.exit_id,
                payload,
                secret_box=ctx.secret_box,
            ),
            args.exit_id,
        )

    async def exits_delete(ctx: ToolContext, args: ExitsDeleteArgs) -> dict:
        await with_not_found(exits_service.delete_exit(ctx.db, args.exit_id), args.exit_id)
        return {"deleted": True, "exit_id": args.exit_id}

    async def exits_check(ctx: ToolContext, args: ExitsCheckArgs) -> dict:
        return await with_not_found(
            exits_service.check_exit(ctx.db, args.exit_id),
            args.exit_id,
        )

    registry.register(
        ToolDefinition(
            name="exits_list",
            description=(
                "Возвращает выходы панели: тип, регион, протокол, здоровье, трафик "
                "и использование в правилах сайтов и группах"
            ),
            args_model=ExitsListArgs,
            scope="exits:read",
            handler=exits_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="exits_create",
            description=(
                "Создаёт выход: node для сервера с ролью exit или external прокси http/socks5. "
                "Учётные данные прокси шифруются и в ответ не возвращаются"
            ),
            args_model=ExitsCreateArgs,
            scope="exits:write",
            handler=exits_create,
            idempotent=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="exits_update",
            description=(
                "Изменяет выход: метку, адрес, порт, протокол, регион, бюджет или учётные данные прокси"
            ),
            args_model=ExitsUpdateArgs,
            scope="exits:write",
            handler=exits_update,
        )
    )
    registry.register(
        ToolDefinition(
            name="exits_delete",
            description=(
                "Удаляет выход, если он не используется в правилах сайтов и группах. Требует confirm: true"
            ),
            args_model=ExitsDeleteArgs,
            scope="exits:danger",
            handler=exits_delete,
            dangerous=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="exits_check",
            description="Проверяет доступность выхода и обновляет его здоровье и задержку",
            args_model=ExitsCheckArgs,
            scope="exits:write",
            handler=exits_check,
        )
    )
