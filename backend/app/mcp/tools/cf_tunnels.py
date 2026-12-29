from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.mcp.pagination import encode_cursor, paginate_sequence
from app.mcp.registry import (
    ConfirmedArguments,
    CreateArguments,
    ListArguments,
    McpToolRegistry,
    ToolArguments,
    ToolContext,
    ToolDefinition,
)
from app.mcp.tools._common import (
    before_id_from_cursor,
    not_found_entity,
    resolve_secret_box,
    start_job,
)
from app.services import cloudflare_tunnels as service


class CfTunnelsSettingsGetArgs(ToolArguments):
    pass


class CfTunnelsSettingsUpdateArgs(ToolArguments):
    api_token: str | None = Field(
        default=None,
        max_length=512,
        description="Новый API-токен Cloudflare; не передавайте, чтобы сохранить текущий",
    )
    zone_id: str | None = Field(
        default=None,
        max_length=64,
        description="Идентификатор DNS-зоны Cloudflare; по умолчанию выбирается автоматически",
    )


class CfTunnelsSettingsCheckArgs(ToolArguments):
    pass


class CfTunnelsPortsArgs(ToolArguments):
    server_id: int = Field(ge=1, description="Идентификатор сервера, на котором ищутся порты")


class CfTunnelsProbeArgs(ToolArguments):
    server_id: int = Field(ge=1, description="Идентификатор сервера для проверки порта")
    port: int = Field(ge=1, le=65535, description="Порт приложения на сервере")


class CfTunnelsListArgs(ListArguments):
    pass


class CfTunnelsCreateArgs(CreateArguments):
    name: str = Field(min_length=1, max_length=128, description="Имя туннеля")
    port: int = Field(ge=1, le=65535, description="Локальный порт приложения")
    server_id: int | None = Field(
        default=None,
        description="Сервер панели; null создаёт внешний туннель без сервера",
    )
    origin_url: str | None = Field(
        default=None,
        max_length=512,
        description="Адрес приложения http:// или https:// вместо 127.0.0.1:порт",
    )


class CfTunnelsGetArgs(ToolArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")


class CfTunnelsActionsArgs(ToolArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")
    action: Literal["pause", "resume", "stop"] = Field(description="Действие с туннелем")


class CfTunnelsCheckArgs(ToolArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")


class CfTunnelsDeleteArgs(ConfirmedArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")
    confirm_name: str = Field(
        min_length=1,
        max_length=128,
        description="Точное имя туннеля для подтверждения удаления",
    )


class CfTunnelsCleanupArgs(ConfirmedArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")


class CfTunnelsOperationsArgs(ListArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")


class CfTunnelsConnectorCommandArgs(ConfirmedArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")


class CfTunnelsConnectorsListArgs(ListArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")


class CfTunnelsConnectorsAddArgs(ToolArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")
    server_id: int = Field(ge=1, description="Сервер, на который добавляется коннектор")


class CfTunnelsConnectorsRemoveArgs(ConfirmedArguments):
    tunnel_id: int = Field(ge=1, description="Идентификатор туннеля")
    server_id: int = Field(ge=1, description="Сервер, с которого снимается коннектор")


def register(registry: McpToolRegistry) -> None:
    async def cf_tunnels_settings_get(ctx: ToolContext, args: CfTunnelsSettingsGetArgs) -> dict:
        return await service.get_settings(ctx.db)

    async def cf_tunnels_settings_update(
        ctx: ToolContext, args: CfTunnelsSettingsUpdateArgs
    ) -> dict:
        payload: dict = {}
        if "api_token" in args.model_fields_set and args.api_token is not None:
            payload["api_token"] = args.api_token
        if "zone_id" in args.model_fields_set and args.zone_id is not None:
            payload["zone_id"] = args.zone_id
        return await service.save_settings(ctx.db, resolve_secret_box(ctx), payload)

    async def cf_tunnels_settings_check(
        ctx: ToolContext, args: CfTunnelsSettingsCheckArgs
    ) -> dict:
        return await service.check_settings(ctx.db, resolve_secret_box(ctx))

    async def cf_tunnels_ports(ctx: ToolContext, args: CfTunnelsPortsArgs) -> dict:
        async with not_found_entity("server", args.server_id):
            return await service.discover_ports(ctx.db, resolve_secret_box(ctx), args.server_id)

    async def cf_tunnels_probe(ctx: ToolContext, args: CfTunnelsProbeArgs) -> dict:
        payload = {"server_id": args.server_id, "port": args.port}
        async with not_found_entity("server", args.server_id):
            return await service.probe_port(ctx.db, resolve_secret_box(ctx), payload)

    async def cf_tunnels_list(ctx: ToolContext, args: CfTunnelsListArgs) -> dict:
        items = await service.list_tunnels(ctx.db)
        return paginate_sequence(items, limit=args.limit, cursor=args.cursor)

    async def cf_tunnels_create(ctx: ToolContext, args: CfTunnelsCreateArgs) -> dict:
        payload = {
            "name": args.name,
            "port": args.port,
            "server_id": args.server_id,
            "origin_url": args.origin_url,
        }
        async with not_found_entity("server", args.server_id or 0, codes=("server_not_found",)):
            tunnel, job = await service.create_tunnel(ctx.db, resolve_secret_box(ctx), payload)
        start_job(ctx, job.id)
        return {
            "tunnel": await service.tunnel_view(ctx.db, tunnel),
            "job_id": job.id,
            "status": job.status,
        }

    async def cf_tunnels_get(ctx: ToolContext, args: CfTunnelsGetArgs) -> dict:
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            tunnel = await service.get_tunnel(ctx.db, args.tunnel_id)
        return await service.tunnel_view(ctx.db, tunnel)

    async def cf_tunnels_actions(ctx: ToolContext, args: CfTunnelsActionsArgs) -> dict:
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            tunnel = await service.apply_action(
                ctx.db, resolve_secret_box(ctx), args.tunnel_id, args.action
            )
        return {"tunnel": await service.tunnel_view(ctx.db, tunnel)}

    async def cf_tunnels_check(ctx: ToolContext, args: CfTunnelsCheckArgs) -> dict:
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            tunnel = await service.check_tunnel(
                ctx.db, resolve_secret_box(ctx), args.tunnel_id
            )
        return {"tunnel": await service.tunnel_view(ctx.db, tunnel)}

    async def cf_tunnels_delete(ctx: ToolContext, args: CfTunnelsDeleteArgs) -> dict:
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            tunnel, job = await service.request_delete(
                ctx.db, args.tunnel_id, {"confirm_name": args.confirm_name}
            )
        start_job(ctx, job.id)
        return {"tunnel_id": tunnel.id, "job_id": job.id, "status": tunnel.status}

    async def cf_tunnels_cleanup(ctx: ToolContext, args: CfTunnelsCleanupArgs) -> dict:
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            tunnel, job = await service.request_cleanup(ctx.db, args.tunnel_id)
        start_job(ctx, job.id)
        return {"tunnel_id": tunnel.id, "job_id": job.id, "status": tunnel.status}

    async def cf_tunnels_operations(ctx: ToolContext, args: CfTunnelsOperationsArgs) -> dict:
        before_id = before_id_from_cursor(args.cursor)
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            items = await service.list_operations(
                ctx.db, args.tunnel_id, limit=args.limit + 1, before_id=before_id
            )
        page = items[: args.limit]
        result: dict = {"items": page}
        if len(items) > args.limit and page:
            result["next_cursor"] = encode_cursor({"before_id": page[-1]["id"]})
        return result

    async def cf_tunnels_connector_command(
        ctx: ToolContext, args: CfTunnelsConnectorCommandArgs
    ) -> dict:
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            return await service.connector_command(
                ctx.db, resolve_secret_box(ctx), args.tunnel_id
            )

    async def cf_tunnels_connectors_list(
        ctx: ToolContext, args: CfTunnelsConnectorsListArgs
    ) -> dict:
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            payload = await service.list_connectors(ctx.db, args.tunnel_id)
        page = paginate_sequence(
            payload["connectors"],
            limit=args.limit,
            cursor=args.cursor,
            id_field="server_id",
        )
        result: dict = {"tunnel_id": payload["tunnel_id"], "items": page["items"]}
        if "next_cursor" in page:
            result["next_cursor"] = page["next_cursor"]
        return result

    async def cf_tunnels_connectors_add(
        ctx: ToolContext, args: CfTunnelsConnectorsAddArgs
    ) -> dict:
        tunnel = None
        job = None
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            async with not_found_entity("server", args.server_id):
                tunnel, job = await service.add_connector(
                    ctx.db, args.tunnel_id, {"server_id": args.server_id}
                )
        assert tunnel is not None and job is not None
        start_job(ctx, job.id)
        return {
            "tunnel_id": tunnel.id,
            "server_id": args.server_id,
            "job_id": job.id,
            "status": job.status,
        }

    async def cf_tunnels_connectors_remove(
        ctx: ToolContext, args: CfTunnelsConnectorsRemoveArgs
    ) -> dict:
        async with not_found_entity("cloudflare_tunnel", args.tunnel_id):
            async with not_found_entity("server", args.server_id):
                tunnel, job = await service.remove_connector(
                    ctx.db, args.tunnel_id, args.server_id
                )
        start_job(ctx, job.id)
        return {
            "tunnel_id": tunnel.id,
            "server_id": args.server_id,
            "job_id": job.id,
            "status": job.status,
        }

    registry.register(
        ToolDefinition(
            name="cf_tunnels_settings_get",
            description=(
                "Возвращает настройки Cloudflare для туннелей: настроен ли токен, "
                "маскированный токен, зону и статус проверки"
            ),
            args_model=CfTunnelsSettingsGetArgs,
            scope="cloudflare:read",
            handler=cf_tunnels_settings_get,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_settings_update",
            description=(
                "Сохраняет API-токен Cloudflare и выбранную DNS-зону после проверки токена; "
                "токен шифруется и в ответах и аудите маскируется"
            ),
            args_model=CfTunnelsSettingsUpdateArgs,
            scope="cloudflare:write",
            handler=cf_tunnels_settings_update,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_settings_check",
            description="Проверяет сохранённый API-токен Cloudflare и обновляет его статус",
            args_model=CfTunnelsSettingsCheckArgs,
            scope="cloudflare:write",
            handler=cf_tunnels_settings_check,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_ports",
            description="Возвращает слушающие порты сервера, пригодные для публикации туннелем",
            args_model=CfTunnelsPortsArgs,
            scope="cloudflare:read",
            handler=cf_tunnels_ports,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_probe",
            description=(
                "Проверяет, отвечает ли приложение по HTTP на 127.0.0.1:<порт> сервера "
                "перед созданием туннеля"
            ),
            args_model=CfTunnelsProbeArgs,
            scope="cloudflare:write",
            handler=cf_tunnels_probe,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_list",
            description="Возвращает Cloudflare-туннели панели с курсорной пагинацией",
            args_model=CfTunnelsListArgs,
            scope="cloudflare:read",
            handler=cf_tunnels_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_create",
            description=(
                "Создаёт туннель и ставит задачу Cloudflare, DNS и ingress; "
                "возвращает job_id, успех задачи не означает готовность коннектора"
            ),
            args_model=CfTunnelsCreateArgs,
            scope="cloudflare:write",
            handler=cf_tunnels_create,
            idempotent=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_get",
            description="Возвращает туннель Cloudflare с сервером, адресом и коннекторами",
            args_model=CfTunnelsGetArgs,
            scope="cloudflare:read",
            handler=cf_tunnels_get,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_actions",
            description="Приостанавливает, возобновляет или останавливает туннель Cloudflare",
            args_model=CfTunnelsActionsArgs,
            scope="cloudflare:write",
            handler=cf_tunnels_actions,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_check",
            description="Проверяет доступность опубликованного туннеля и обновляет его статус",
            args_model=CfTunnelsCheckArgs,
            scope="cloudflare:write",
            handler=cf_tunnels_check,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_delete",
            description=(
                "Удаляет туннель Cloudflare и ставит задачу очистки; требует точное имя туннеля "
                "и confirm: true"
            ),
            args_model=CfTunnelsDeleteArgs,
            scope="cloudflare:danger",
            handler=cf_tunnels_delete,
            dangerous=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_cleanup",
            description="Повторяет очистку туннеля, требующего очистки; требует confirm: true",
            args_model=CfTunnelsCleanupArgs,
            scope="cloudflare:danger",
            handler=cf_tunnels_cleanup,
            dangerous=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_operations",
            description=(
                "Возвращает журнал операций туннеля Cloudflare с шагами задач "
                "и курсорной пагинацией"
            ),
            args_model=CfTunnelsOperationsArgs,
            scope="cloudflare:read",
            handler=cf_tunnels_operations,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_connector_command",
            description=(
                "Возвращает токен коннектора и готовые команды запуска cloudflared; "
                "токен выдаётся один раз в ответе и не попадает в аудит и логи, требует confirm: true"
            ),
            args_model=CfTunnelsConnectorCommandArgs,
            scope="cloudflare:danger",
            handler=cf_tunnels_connector_command,
            dangerous=True,
            mask_result=False,
            audit_result=False,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_connectors_list",
            description="Возвращает коннекторы туннеля Cloudflare с курсорной пагинацией",
            args_model=CfTunnelsConnectorsListArgs,
            scope="cloudflare:read",
            handler=cf_tunnels_connectors_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_connectors_add",
            description="Ставит задачу установки коннектора cloudflared на сервер панели",
            args_model=CfTunnelsConnectorsAddArgs,
            scope="cloudflare:write",
            handler=cf_tunnels_connectors_add,
        )
    )
    registry.register(
        ToolDefinition(
            name="cf_tunnels_connectors_remove",
            description="Ставит задачу снятия коннектора cloudflared с сервера; требует confirm: true",
            args_model=CfTunnelsConnectorsRemoveArgs,
            scope="cloudflare:danger",
            handler=cf_tunnels_connectors_remove,
            dangerous=True,
        )
    )
