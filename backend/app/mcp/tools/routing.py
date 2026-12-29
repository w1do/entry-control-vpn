from __future__ import annotations

from pydantic import Field

from app.mcp.pagination import paginate_sequence
from app.mcp.registry import (
    ListArguments,
    McpToolRegistry,
    ToolArguments,
    ToolContext,
    ToolDefinition,
)
from app.mcp.tools._helpers import ASYNC_NOTE, with_not_found
from app.services import routing as routing_service


class RoutingProfileGetArgs(ToolArguments):
    pass


class RoutingProfileUpdateArgs(ToolArguments):
    enabled: bool | None = Field(
        default=None,
        description="Включить или выключить глобальную маршрутизацию через выходы",
    )
    default_exit_ids: list[int] | None = Field(
        default=None,
        description="Выходы по умолчанию для трафика вне правил",
    )


class RoutingCheckArgs(ToolArguments):
    domain: str = Field(
        min_length=1,
        max_length=253,
        description="Домен для проверки: какой маршрут выберет компилятор",
    )
    client_id: int | None = Field(
        default=None,
        description="Клиент, для которого проверяется маршрут его группы",
    )


class RoutingApplyArgs(ToolArguments):
    pass


class RoutingRevisionsListArgs(ListArguments):
    pass


class RoutingRevisionGetArgs(ToolArguments):
    revision_id: int = Field(description="Идентификатор ревизии маршрутизации")


def register(registry: McpToolRegistry) -> None:
    async def routing_profile_get(ctx: ToolContext, args: RoutingProfileGetArgs) -> dict:
        return await routing_service.get_profile(ctx.db, secret_box=ctx.secret_box)

    async def routing_profile_update(ctx: ToolContext, args: RoutingProfileUpdateArgs) -> dict:
        payload = args.model_dump(mode="json", exclude_unset=True, exclude_none=True)
        return await routing_service.update_profile(
            ctx.db,
            payload,
            secret_box=ctx.secret_box,
        )

    async def routing_check(ctx: ToolContext, args: RoutingCheckArgs) -> dict:
        return await with_not_found(
            routing_service.check_route(
                ctx.db,
                {"domain": args.domain, "client_id": args.client_id},
                secret_box=ctx.secret_box,
                artifacts_dir=ctx.settings.artifacts_dir,
            ),
            args.client_id,
        )

    async def routing_apply(ctx: ToolContext, args: RoutingApplyArgs) -> dict:
        result = await routing_service.apply_routing(ctx.db, secret_box=ctx.secret_box)
        runner = getattr(ctx.app_state, "job_runner", None)
        if runner is not None:
            runner.start(result["job_id"])
        result["note"] = ASYNC_NOTE
        return result

    async def routing_revisions_list(ctx: ToolContext, args: RoutingRevisionsListArgs) -> dict:
        items = await routing_service.list_revisions(ctx.db)
        return paginate_sequence(items, limit=args.limit, cursor=args.cursor)

    async def routing_revision_get(ctx: ToolContext, args: RoutingRevisionGetArgs) -> dict:
        return await with_not_found(
            routing_service.get_revision(ctx.db, args.revision_id),
            args.revision_id,
        )

    registry.register(
        ToolDefinition(
            name="routing_profile_get",
            description=(
                "Возвращает профиль маршрутизации: выход по умолчанию, готовность, "
                "проблемы, выходы, правила сайтов и группы"
            ),
            args_model=RoutingProfileGetArgs,
            scope="routing:read",
            handler=routing_profile_get,
        )
    )
    registry.register(
        ToolDefinition(
            name="routing_profile_update",
            description=(
                "Изменяет профиль маршрутизации: выходы по умолчанию и включение. "
                "Неготовый включённый профиль отклоняется с issues"
            ),
            args_model=RoutingProfileUpdateArgs,
            scope="routing:write",
            handler=routing_profile_update,
        )
    )
    registry.register(
        ToolDefinition(
            name="routing_check",
            description=(
                "Проверяет, какой маршрут выберет компилятор для домена, при необходимости "
                "с учётом группы клиента"
            ),
            args_model=RoutingCheckArgs,
            scope="routing:write",
            handler=routing_check,
        )
    )
    registry.register(
        ToolDefinition(
            name="routing_apply",
            description=(
                "Компилирует конфигурацию узлов и создаёт ревизию с заданием apply; "
                "возвращает revision_id и job_id, успех job не означает, что узел применил конфигурацию"
            ),
            args_model=RoutingApplyArgs,
            scope="routing:write",
            handler=routing_apply,
        )
    )
    registry.register(
        ToolDefinition(
            name="routing_revisions_list",
            description="Возвращает ревизии маршрутизации: статус, время применения, хэши конфигов",
            args_model=RoutingRevisionsListArgs,
            scope="routing:read",
            handler=routing_revisions_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="routing_revision_get",
            description=(
                "Возвращает ревизию маршрутизации с конфигурациями узлов; приватные ключи REALITY маскируются"
            ),
            args_model=RoutingRevisionGetArgs,
            scope="routing:read",
            handler=routing_revision_get,
        )
    )
