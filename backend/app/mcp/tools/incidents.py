from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.mcp.pagination import encode_cursor
from app.mcp.registry import ListArguments, McpToolRegistry, ToolArguments, ToolContext, ToolDefinition
from app.mcp.tools._common import before_id_from_cursor, not_found_entity
from app.services.incidents import (
    ack_incident,
    list_incidents,
    resolve_incident,
)

IncidentStatus = Literal["open", "ack", "resolved"]
IncidentSeverity = Literal["info", "warning", "critical"]


class IncidentsListArgs(ListArguments):
    status: IncidentStatus | None = Field(
        default=None, description="Фильтр по статусу: open, ack или resolved"
    )
    severity: IncidentSeverity | None = Field(
        default=None, description="Фильтр по важности: info, warning или critical"
    )


class IncidentsAckArgs(ToolArguments):
    incident_id: int = Field(ge=1, description="Идентификатор инцидента")


class IncidentsResolveArgs(ToolArguments):
    incident_id: int = Field(ge=1, description="Идентификатор инцидента")


def register(registry: McpToolRegistry) -> None:
    async def incidents_list(ctx: ToolContext, args: IncidentsListArgs) -> dict:
        before_id = before_id_from_cursor(args.cursor)
        items, next_before_id = await list_incidents(
            ctx.db,
            status=args.status,
            severity=args.severity,
            limit=args.limit,
            before_id=before_id,
        )
        result: dict = {"items": items}
        if next_before_id is not None:
            result["next_cursor"] = encode_cursor({"before_id": next_before_id})
        return result

    async def incidents_ack(ctx: ToolContext, args: IncidentsAckArgs) -> dict:
        async with not_found_entity("incident", args.incident_id):
            return await ack_incident(
                ctx.db,
                args.incident_id,
                actor=f"agent:{ctx.key_id}",
                ip=ctx.ip,
                user_agent=ctx.user_agent,
            )

    async def incidents_resolve(ctx: ToolContext, args: IncidentsResolveArgs) -> dict:
        async with not_found_entity("incident", args.incident_id):
            return await resolve_incident(
                ctx.db,
                args.incident_id,
                actor=f"agent:{ctx.key_id}",
                ip=ctx.ip,
                user_agent=ctx.user_agent,
            )

    registry.register(
        ToolDefinition(
            name="incidents_list",
            description=(
                "Возвращает инциденты панели от новых к старым с фильтрами "
                "по статусу и важности и курсорной пагинацией"
            ),
            args_model=IncidentsListArgs,
            scope="incidents:read",
            handler=incidents_list,
        )
    )
    registry.register(
        ToolDefinition(
            name="incidents_ack",
            description="Отмечает инцидент как принятый в работу",
            args_model=IncidentsAckArgs,
            scope="incidents:write",
            handler=incidents_ack,
        )
    )
    registry.register(
        ToolDefinition(
            name="incidents_resolve",
            description="Закрывает инцидент",
            args_model=IncidentsResolveArgs,
            scope="incidents:write",
            handler=incidents_resolve,
        )
    )
