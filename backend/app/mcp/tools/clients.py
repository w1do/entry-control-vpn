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
from app.mcp.tools._common import not_found_entity, resolve_secret_box
from app.services.clients import client_connection as client_connection_service
from app.services.clients import client_link as client_link_service
from app.services.clients import client_profile as client_profile_service
from app.services.clients import client_qr as client_qr_service
from app.services.clients import client_stats as client_stats_service
from app.services.clients import create_client as create_client_service
from app.services.clients import delete_client as delete_client_service
from app.services.clients import get_client_view
from app.services.clients import list_clients as list_clients_service
from app.services.clients import update_client as update_client_service


class ClientsListArgs(ListArguments):
    pass


class ClientsGetArgs(ToolArguments):
    client_id: int = Field(ge=1, description="Идентификатор клиента")


class ClientsCreateArgs(CreateArguments):
    name: str = Field(min_length=1, max_length=128, description="Имя клиента")
    traffic_limit_bytes: int | None = Field(
        default=None, ge=1, description="Лимит трафика в байтах; null без лимита"
    )
    group_id: int | None = Field(
        default=None, ge=1, description="Группа настроек клиента; null без группы"
    )


class ClientsUpdateArgs(ToolArguments):
    client_id: int = Field(ge=1, description="Идентификатор клиента")
    name: str | None = Field(default=None, min_length=1, max_length=128, description="Новое имя клиента")
    enabled: bool | None = Field(default=None, description="Включён ли клиент")
    traffic_limit_bytes: int | None = Field(
        default=None, ge=1, description="Лимит трафика в байтах; null снимает лимит"
    )
    group_id: int | None = Field(
        default=None, ge=1, description="Группа настроек клиента; null убирает из группы"
    )


class ClientsDeleteArgs(ConfirmedArguments):
    client_id: int = Field(ge=1, description="Идентификатор клиента")


class ClientsLinkArgs(ToolArguments):
    client_id: int = Field(ge=1, description="Идентификатор клиента")
    server_id: int | None = Field(
        default=None, ge=1, description="Entry-сервер; по умолчанию выбирается автоматически"
    )


class ClientsConnectionArgs(ToolArguments):
    client_id: int = Field(ge=1, description="Идентификатор клиента")
    server_id: int | None = Field(
        default=None, ge=1, description="Entry-сервер; по умолчанию выбирается автоматически"
    )


class ClientsQrArgs(ToolArguments):
    client_id: int = Field(ge=1, description="Идентификатор клиента")
    server_id: int | None = Field(
        default=None, ge=1, description="Entry-сервер; по умолчанию выбирается автоматически"
    )
    mode: Literal["smart", "vless"] = Field(
        default="vless", description="Режим QR: smart — ссылка подписки, vless — ссылка подключения"
    )
    variant: str | None = Field(
        default=None, max_length=32, description="Транспорт: tcp-vision, tcp, xhttp или grpc"
    )


class ClientsProfileArgs(ToolArguments):
    client_id: int = Field(ge=1, description="Идентификатор клиента")
    mode: Literal["smart", "vless"] = Field(
        default="smart", description="Профиль: smart — JSON умного профиля, vless — ссылка подключения"
    )
    server_id: int | None = Field(
        default=None, ge=1, description="Entry-сервер; по умолчанию выбирается автоматически"
    )


class ClientsStatsArgs(ToolArguments):
    client_id: int = Field(ge=1, description="Идентификатор клиента")


def register(registry: McpToolRegistry) -> None:
    async def clients_list(ctx: ToolContext, args: ClientsListArgs) -> dict:
        items = await list_clients_service(ctx.db)
        return paginate_sequence(items, limit=args.limit, cursor=args.cursor)

    async def clients_get(ctx: ToolContext, args: ClientsGetArgs) -> dict:
        async with not_found_entity("client", args.client_id):
            return await get_client_view(ctx.db, args.client_id)

    async def clients_create(ctx: ToolContext, args: ClientsCreateArgs) -> dict:
        payload = {
            "name": args.name,
            "traffic_limit_bytes": args.traffic_limit_bytes,
            "group_id": args.group_id,
        }
        async with not_found_entity("group", args.group_id or 0, codes=("group_not_found",)):
            return await create_client_service(ctx.db, payload, resolve_secret_box(ctx))

    async def clients_update(ctx: ToolContext, args: ClientsUpdateArgs) -> dict:
        payload: dict = {}
        if args.name is not None:
            payload["name"] = args.name
        if args.enabled is not None:
            payload["enabled"] = args.enabled
        if "traffic_limit_bytes" in args.model_fields_set:
            payload["traffic_limit_bytes"] = args.traffic_limit_bytes
        if "group_id" in args.model_fields_set:
            payload["group_id"] = args.group_id
        async with not_found_entity("client", args.client_id, codes=("client_not_found",)):
            async with not_found_entity(
                "group", args.group_id or 0, codes=("group_not_found",)
            ):
                return await update_client_service(
                    ctx.db, args.client_id, payload, resolve_secret_box(ctx)
                )

    async def clients_delete(ctx: ToolContext, args: ClientsDeleteArgs) -> dict:
        async with not_found_entity("client", args.client_id, codes=("client_not_found",)):
            await delete_client_service(ctx.db, args.client_id, resolve_secret_box(ctx))
        return {"deleted": True, "client_id": args.client_id}

    async def clients_link(ctx: ToolContext, args: ClientsLinkArgs) -> dict:
        async with not_found_entity("client", args.client_id, codes=("client_not_found",)):
            return await client_link_service(
                ctx.db, args.client_id, server_id=args.server_id
            )

    async def clients_connection(ctx: ToolContext, args: ClientsConnectionArgs) -> dict:
        async with not_found_entity("client", args.client_id, codes=("client_not_found",)):
            return await client_connection_service(
                ctx.db,
                args.client_id,
                server_id=args.server_id,
                public_base_url=ctx.settings.public_base_url,
            )

    async def clients_qr(ctx: ToolContext, args: ClientsQrArgs) -> dict:
        async with not_found_entity("client", args.client_id, codes=("client_not_found",)):
            svg = await client_qr_service(
                ctx.db,
                args.client_id,
                server_id=args.server_id,
                mode=args.mode,
                variant=args.variant,
                public_base_url=ctx.settings.public_base_url,
            )
        return {"client_id": args.client_id, "mode": args.mode, "variant": args.variant, "svg": svg}

    async def clients_profile(ctx: ToolContext, args: ClientsProfileArgs) -> dict:
        async with not_found_entity("client", args.client_id, codes=("client_not_found",)):
            profile = await client_profile_service(
                ctx.db, args.client_id, mode=args.mode, server_id=args.server_id
            )
        return {"client_id": args.client_id, **profile}

    async def clients_stats(ctx: ToolContext, args: ClientsStatsArgs) -> dict:
        async with not_found_entity("client", args.client_id, codes=("client_not_found",)):
            return await client_stats_service(ctx.db, args.client_id)

    registry.register(
        ToolDefinition(
            name="clients_list",
            description=(
                "Возвращает клиентов панели: группу, подписку, лимиты, "
                "трафик и время последней активности, с курсорной пагинацией"
            ),
            args_model=ClientsListArgs,
            scope="clients:read",
            handler=clients_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="clients_get",
            description="Возвращает клиента панели с группой, подпиской и трафиком",
            args_model=ClientsGetArgs,
            scope="clients:read",
            handler=clients_get,
        )
    )
    registry.register(
        ToolDefinition(
            name="clients_create",
            description=(
                "Создаёт клиента с UUID, подпиской и тегом; применяет маршрутизацию, "
                "повтор с тем же idempotency_key не создаёт дубль"
            ),
            args_model=ClientsCreateArgs,
            scope="clients:write",
            handler=clients_create,
            idempotent=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="clients_update",
            description="Меняет имя, доступность, лимит трафика или группу клиента",
            args_model=ClientsUpdateArgs,
            scope="clients:write",
            handler=clients_update,
        )
    )
    registry.register(
        ToolDefinition(
            name="clients_delete",
            description="Удаляет клиента; требует confirm: true",
            args_model=ClientsDeleteArgs,
            scope="clients:danger",
            handler=clients_delete,
            dangerous=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="clients_link",
            description="Возвращает VLESS-ссылку клиента на entry-сервер",
            args_model=ClientsLinkArgs,
            scope="clients:read",
            handler=clients_link,
        )
    )
    registry.register(
        ToolDefinition(
            name="clients_connection",
            description=(
                "Возвращает варианты подключения клиента, exit по умолчанию и ссылку подписки"
            ),
            args_model=ClientsConnectionArgs,
            scope="clients:read",
            handler=clients_connection,
        )
    )
    registry.register(
        ToolDefinition(
            name="clients_qr",
            description="Возвращает QR-код клиента в виде SVG-строки для выбранного режима",
            args_model=ClientsQrArgs,
            scope="clients:read",
            handler=clients_qr,
        )
    )
    registry.register(
        ToolDefinition(
            name="clients_profile",
            description="Возвращает умный JSON-профиль клиента или VLESS-ссылку",
            args_model=ClientsProfileArgs,
            scope="clients:read",
            handler=clients_profile,
        )
    )
    registry.register(
        ToolDefinition(
            name="clients_stats",
            description="Возвращает трафик клиента за 24 часа, 7 и 30 дней и его лимит",
            args_model=ClientsStatsArgs,
            scope="clients:read",
            handler=clients_stats,
        )
    )
