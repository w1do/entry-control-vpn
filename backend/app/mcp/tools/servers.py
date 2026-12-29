from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.api.errors import ApiError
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
from app.mcp.tools._helpers import ASYNC_NOTE, with_not_found
from app.services import servers as servers_service
from app.services.servers import AGENT_DELIVERED_ACTIONS, DESTRUCTIVE_ACTIONS


class ServersListArgs(ListArguments):
    roles: Literal["entry", "exit", "both"] | None = Field(
        default=None,
        description="Фильтр по роли узла: entry, exit или both",
    )
    status: str | None = Field(
        default=None,
        max_length=24,
        description="Фильтр по статусу узла, например online или new",
    )


class ServersGetArgs(ToolArguments):
    server_id: int = Field(description="Идентификатор сервера")


class ServersCreateArgs(CreateArguments):
    name: str = Field(min_length=1, max_length=128, description="Имя сервера, уникальное в панели")
    host: str = Field(min_length=1, max_length=255, description="IP-адрес или домен узла")
    roles: Literal["entry", "exit", "both"] = Field(
        default="entry",
        description="Роль узла: entry, exit или both",
    )
    region: str | None = Field(default=None, max_length=32, description="Регион узла")
    ssh_port: int = Field(default=22, ge=1, le=65535, description="Порт SSH на узле")
    ssh_user: str = Field(default="root", max_length=64, description="SSH-пользователь узла")
    auth_type: Literal["password", "key"] = Field(
        default="password",
        description="Способ SSH-аутентификации: password или key",
    )
    password: str | None = Field(default=None, description="SSH-пароль при auth_type=password")
    private_key: str | None = Field(
        default=None,
        description="Приватный SSH-ключ при auth_type=key",
    )
    reality_target: str | None = Field(
        default=None,
        max_length=253,
        description="Домен маскировки REALITY, например www.microsoft.com",
    )


class ServersUpdateArgs(ToolArguments):
    server_id: int = Field(description="Идентификатор сервера")
    preferred_variant: str = Field(
        description="Предпочитаемый транспорт: tcp-vision, tcp, xhttp или grpc",
    )


class ServersDeleteArgs(ConfirmedArguments):
    server_id: int = Field(description="Идентификатор сервера")
    force: bool = Field(
        default=False,
        description="Удалить запись сразу, без задания uninstall на узле",
    )


class ServersPreflightArgs(ToolArguments):
    host: str = Field(min_length=1, max_length=255, description="IP-адрес или домен узла")
    port: int = Field(default=22, ge=1, le=65535, description="Порт SSH")
    user: str = Field(default="root", max_length=64, description="SSH-пользователь")
    auth_type: Literal["password", "key"] = Field(
        default="password",
        description="Способ SSH-аутентификации: password или key",
    )
    password: str | None = Field(default=None, description="SSH-пароль при auth_type=password")
    private_key: str | None = Field(
        default=None,
        description="Приватный SSH-ключ при auth_type=key",
    )


class ServersActionsArgs(ToolArguments):
    server_id: int = Field(description="Идентификатор сервера")
    action: Literal["reapply", "restart", "reinstall", "diagnose"] = Field(
        description="Действие на узле: reapply, restart, reinstall или diagnose",
    )
    confirm: bool = Field(
        default=False,
        description="Подтверждение деструктивного действия reinstall: передайте true",
    )


class ServersDiagnosticsArgs(ToolArguments):
    server_id: int = Field(description="Идентификатор сервера")


def register(registry: McpToolRegistry) -> None:
    async def servers_list(ctx: ToolContext, args: ServersListArgs) -> dict:
        items = await servers_service.list_servers(
            ctx.db,
            roles=args.roles,
            status=args.status,
        )
        return paginate_sequence(items, limit=args.limit, cursor=args.cursor)

    async def servers_get(ctx: ToolContext, args: ServersGetArgs) -> dict:
        return await with_not_found(
            servers_service.get_server_detail(ctx.db, args.server_id),
            args.server_id,
        )

    async def servers_create(ctx: ToolContext, args: ServersCreateArgs) -> dict:
        result = await servers_service.create_server(
            ctx.db,
            secret_box=ctx.secret_box,
            actor=f"agent:{ctx.key_id}",
            name=args.name,
            host=args.host,
            roles=args.roles,
            region=args.region,
            auth_type=args.auth_type,
            password=args.password,
            private_key=args.private_key,
            ssh_port=args.ssh_port,
            ssh_user=args.ssh_user,
            reality_target=args.reality_target,
        )
        runner = getattr(ctx.app_state, "job_runner", None)
        if runner is not None:
            runner.start(result["job_id"])
        result["note"] = ASYNC_NOTE
        return result

    async def servers_update(ctx: ToolContext, args: ServersUpdateArgs) -> dict:
        return await with_not_found(
            servers_service.update_server(
                ctx.db,
                args.server_id,
                {"preferred_variant": args.preferred_variant},
                actor=f"agent:{ctx.key_id}",
            ),
            args.server_id,
        )

    async def servers_delete(ctx: ToolContext, args: ServersDeleteArgs) -> dict:
        actor = f"agent:{ctx.key_id}"
        server = await with_not_found(
            servers_service.server_or_404(ctx.db, args.server_id),
            args.server_id,
        )
        result = await with_not_found(
            servers_service.delete_server(
                ctx.db,
                args.server_id,
                actor=actor,
                confirm_name=server.name,
                force=args.force,
            ),
            args.server_id,
        )
        if "job_id" in result:
            runner = getattr(ctx.app_state, "job_runner", None)
            if runner is not None:
                runner.start(result["job_id"])
            result["note"] = ASYNC_NOTE
        return result

    async def servers_preflight(ctx: ToolContext, args: ServersPreflightArgs) -> dict:
        return await servers_service.preflight_server(
            host=args.host,
            port=args.port,
            user=args.user,
            auth_type=args.auth_type,
            password=args.password,
            private_key=args.private_key,
        )

    async def servers_actions(ctx: ToolContext, args: ServersActionsArgs) -> dict:
        if args.action in DESTRUCTIVE_ACTIONS and not args.confirm:
            raise ApiError(
                "confirmation_required",
                "Требуется подтверждение опасного действия: передайте confirm: true",
                400,
                details={"tool": "servers_actions", "required_argument": "confirm"},
            )
        result = await with_not_found(
            servers_service.run_server_action(
                ctx.db,
                args.server_id,
                args.action,
                actor=f"agent:{ctx.key_id}",
            ),
            args.server_id,
        )
        if args.action not in AGENT_DELIVERED_ACTIONS:
            runner = getattr(ctx.app_state, "job_runner", None)
            if runner is not None:
                runner.start(result["job_id"])
        result["note"] = ASYNC_NOTE
        return result

    async def servers_diagnostics(ctx: ToolContext, args: ServersDiagnosticsArgs) -> dict:
        return await with_not_found(
            servers_service.get_server_diagnostics(ctx.db, args.server_id),
            args.server_id,
        )

    registry.register(
        ToolDefinition(
            name="servers_list",
            description=(
                "Возвращает серверы панели: роль, регион, статус узла, ревизию, "
                "трафик за 24 часа, uptime и параметры REALITY без приватных ключей"
            ),
            args_model=ServersListArgs,
            scope="servers:read",
            handler=servers_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="servers_get",
            description=(
                "Возвращает сервер по идентификатору: параметры REALITY, порты, "
                "трафик за 24 часа, uptime, ревизию и доступные действия"
            ),
            args_model=ServersGetArgs,
            scope="servers:read",
            handler=servers_get,
        )
    )
    registry.register(
        ToolDefinition(
            name="servers_create",
            description=(
                "Создаёт сервер и ставит провижининг в очередь; возвращает server_id и job_id. "
                "Успех job не означает, что узел применил конфигурацию"
            ),
            args_model=ServersCreateArgs,
            scope="servers:write",
            handler=servers_create,
            idempotent=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="servers_update",
            description="Меняет предпочитаемый транспорт сервера",
            args_model=ServersUpdateArgs,
            scope="servers:write",
            handler=servers_update,
        )
    )
    registry.register(
        ToolDefinition(
            name="servers_delete",
            description=(
                "Удаляет сервер: ставит задание uninstall в очередь или удаляет запись сразу при force. "
                "Требует confirm: true"
            ),
            args_model=ServersDeleteArgs,
            scope="servers:danger",
            handler=servers_delete,
            dangerous=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="servers_preflight",
            description=(
                "Проверяет доступность узла по SSH и возвращает ОС, архитектуру, права "
                "и занятость порта 443 без сохранения сервера"
            ),
            args_model=ServersPreflightArgs,
            scope="servers:read",
            handler=servers_preflight,
        )
    )
    registry.register(
        ToolDefinition(
            name="servers_actions",
            description=(
                "Запускает действие на узле: reapply, restart, reinstall или diagnose. "
                "Возвращает job_id; reinstall требует confirm: true, успех job не означает применение узлом"
            ),
            args_model=ServersActionsArgs,
            scope="servers:write",
            handler=servers_actions,
        )
    )
    registry.register(
        ToolDefinition(
            name="servers_diagnostics",
            description="Возвращает статус сервера и последний отчёт диагностики узла",
            args_model=ServersDiagnosticsArgs,
            scope="servers:read",
            handler=servers_diagnostics,
        )
    )
