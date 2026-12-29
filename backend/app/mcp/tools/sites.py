from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.api.errors import ApiError
from app.mcp.pagination import decode_cursor, encode_cursor, paginate_sequence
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
from app.services import sites as sites_service
from app.services.presets import preset_list


def _invalid_cursor() -> ApiError:
    return ApiError(
        "validation_failed",
        "Некорректный курсор",
        400,
        details={"fields": [{"field": "cursor", "message": "Некорректный курсор"}]},
    )


class SitesPresetsArgs(ListArguments):
    pass


class SitesListArgs(ListArguments):
    group_id: int | None = Field(
        default=None,
        description="Фильтр по идентификатору группы настроек",
    )


class SitesCreateArgs(CreateArguments):
    preset_key: str | None = Field(
        default=None,
        max_length=64,
        description="Ключ пресета сайтов, например anthropic или openai",
    )
    name: str | None = Field(
        default=None,
        max_length=128,
        description="Название правила; для пресета берётся из пресета",
    )
    match_type: Literal["domain", "wildcard", "regexp", "geosite"] | None = Field(
        default=None,
        description="Тип сопоставления: domain, wildcard, regexp или geosite",
    )
    values: list[str] | None = Field(
        default=None,
        description="Значения правила: домены, шаблоны или geosite-категории",
    )
    allowed_exit_ids: list[int] = Field(
        default_factory=list,
        description="Выходы, через которые разрешён трафик правила",
    )
    group_id: int | None = Field(
        default=None,
        description="Группа настроек, для которой действует правило",
    )


class SitesUpdateArgs(ToolArguments):
    rule_id: int = Field(description="Идентификатор правила сайтов")
    name: str | None = Field(default=None, max_length=128, description="Новое название правила")
    match_type: Literal["domain", "wildcard", "regexp", "geosite"] | None = Field(
        default=None,
        description="Тип сопоставления при изменении values",
    )
    values: list[str] | None = Field(default=None, description="Новые значения правила")
    allowed_exit_ids: list[int] | None = Field(
        default=None,
        description="Новый список разрешённых выходов",
    )
    group_id: int | None = Field(
        default=None,
        description="Группа настроек; null убирает привязку к группе",
    )
    enabled: bool | None = Field(default=None, description="Включить или отключить правило")
    position: int | None = Field(default=None, description="Позиция правила в списке")


class SitesDeleteArgs(ConfirmedArguments):
    rule_id: int = Field(description="Идентификатор правила сайтов")


def register(registry: McpToolRegistry) -> None:
    async def sites_presets(ctx: ToolContext, args: SitesPresetsArgs) -> dict:
        items = sorted(preset_list(), key=lambda item: item["key"])
        after_key = None
        if args.cursor:
            parsed = decode_cursor(args.cursor)
            after_key = parsed.get("after_key")
            if not isinstance(after_key, str):
                raise _invalid_cursor()
        if after_key is not None:
            items = [item for item in items if item["key"] > after_key]
        page = items[: args.limit]
        result: dict = {"items": page}
        if len(items) > args.limit and page:
            result["next_cursor"] = encode_cursor({"after_key": page[-1]["key"]})
        return result

    async def sites_list(ctx: ToolContext, args: SitesListArgs) -> dict:
        items = await sites_service.list_sites(ctx.db, group_id=args.group_id)
        return paginate_sequence(items, limit=args.limit, cursor=args.cursor)

    async def sites_create(ctx: ToolContext, args: SitesCreateArgs) -> dict:
        payload = args.model_dump(mode="json", exclude_unset=True, exclude_none=True)
        payload.pop("idempotency_key", None)
        return await with_not_found(sites_service.create_site(ctx.db, payload))

    async def sites_update(ctx: ToolContext, args: SitesUpdateArgs) -> dict:
        payload = drop_none(
            args.model_dump(mode="json", exclude_unset=True),
            keep_none={"group_id"},
        )
        payload.pop("rule_id", None)
        return await with_not_found(
            sites_service.update_site(ctx.db, args.rule_id, payload),
            args.rule_id,
        )

    async def sites_delete(ctx: ToolContext, args: SitesDeleteArgs) -> dict:
        await with_not_found(sites_service.delete_site(ctx.db, args.rule_id), args.rule_id)
        return {"deleted": True, "rule_id": args.rule_id}

    registry.register(
        ToolDefinition(
            name="sites_presets",
            description="Возвращает каталог пресетов правил сайтов: Anthropic, OpenAI, Google, Telegram и другие",
            args_model=SitesPresetsArgs,
            scope="sites:read",
            handler=sites_presets,
        )
    )
    registry.register(
        ToolDefinition(
            name="sites_list",
            description=(
                "Возвращает правила сайтов: домены или geosite, разрешённые выходы, группу и позицию"
            ),
            args_model=SitesListArgs,
            scope="sites:read",
            handler=sites_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="sites_create",
            description=(
                "Создаёт правило сайтов по пресету или своим значениям; российские домены "
                "и category-ru запрещены, трафик идёт только через allowlist выходов"
            ),
            args_model=SitesCreateArgs,
            scope="sites:write",
            handler=sites_create,
            idempotent=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="sites_update",
            description="Изменяет правило сайтов: значения, выходы, группу, позицию или включение",
            args_model=SitesUpdateArgs,
            scope="sites:write",
            handler=sites_update,
        )
    )
    registry.register(
        ToolDefinition(
            name="sites_delete",
            description="Удаляет правило сайтов. Требует confirm: true",
            args_model=SitesDeleteArgs,
            scope="sites:danger",
            handler=sites_delete,
            dangerous=True,
        )
    )
