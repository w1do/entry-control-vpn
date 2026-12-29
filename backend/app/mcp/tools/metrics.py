from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.mcp.registry import McpToolRegistry, ToolArguments, ToolContext, ToolDefinition
from app.mcp.tools._common import not_found_entity
from app.services.metrics import client_metrics as client_metrics_service
from app.services.metrics import node_metrics as node_metrics_service
from app.services.metrics import overview
from app.services.metrics import traffic as traffic_service

RangeName = Literal["24h", "7d", "30d"]


class MetricsOverviewArgs(ToolArguments):
    pass


class MetricsTrafficArgs(ToolArguments):
    range_name: RangeName = Field(default="24h", description="Период: 24h, 7d или 30d")
    group_by: Literal["server", "client"] = Field(
        default="server", description="Группировка: server по узлам или client по клиентам"
    )


class MetricsNodeArgs(ToolArguments):
    server_id: int = Field(ge=1, description="Идентификатор сервера")
    range_name: RangeName = Field(default="24h", description="Период: 24h, 7d или 30d")


class MetricsClientArgs(ToolArguments):
    client_id: int = Field(ge=1, description="Идентификатор клиента")
    range_name: RangeName = Field(default="24h", description="Период: 24h, 7d или 30d")


def register(registry: McpToolRegistry) -> None:
    async def metrics_overview(ctx: ToolContext, args: MetricsOverviewArgs) -> dict:
        return await overview(ctx.db)

    async def metrics_traffic(ctx: ToolContext, args: MetricsTrafficArgs) -> dict:
        return await traffic_service(ctx.db, args.range_name, args.group_by)

    async def metrics_node(ctx: ToolContext, args: MetricsNodeArgs) -> dict:
        async with not_found_entity("server", args.server_id, codes=("server_not_found",)):
            return await node_metrics_service(ctx.db, args.server_id, args.range_name)

    async def metrics_client(ctx: ToolContext, args: MetricsClientArgs) -> dict:
        async with not_found_entity("client", args.client_id, codes=("client_not_found",)):
            return await client_metrics_service(ctx.db, args.client_id, args.range_name)

    registry.register(
        ToolDefinition(
            name="metrics_overview",
            description=(
                "Сводка состояния панели: узлы online/degraded, трафик за сегодня, "
                "активные соединения, ошибки за час, открытые инциденты и routing"
            ),
            args_model=MetricsOverviewArgs,
            scope="metrics:read",
            handler=metrics_overview,
        )
    )
    registry.register(
        ToolDefinition(
            name="metrics_traffic",
            description=(
                "Возвращает временные ряды трафика за период с группировкой по серверам или клиентам"
            ),
            args_model=MetricsTrafficArgs,
            scope="metrics:read",
            handler=metrics_traffic,
        )
    )
    registry.register(
        ToolDefinition(
            name="metrics_node",
            description=(
                "Возвращает метрики узла: uptime и простои, ряд трафика, трафик по клиентам и итог"
            ),
            args_model=MetricsNodeArgs,
            scope="metrics:read",
            handler=metrics_node,
        )
    )
    registry.register(
        ToolDefinition(
            name="metrics_client",
            description="Возвращает трафик клиента за период, его лимит и временной ряд",
            args_model=MetricsClientArgs,
            scope="metrics:read",
            handler=metrics_client,
        )
    )
