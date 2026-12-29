from __future__ import annotations

from typing import Any

from pydantic import Field

from app.api.errors import ApiError
from app.mcp.registry import (
    ConfirmedArguments,
    McpToolRegistry,
    ToolArguments,
    ToolContext,
    ToolDefinition,
)
from app.mcp.tools._common import resolve_secret_box
from app.services.backup import (
    BackupError,
    backup_config,
    export_payload,
    import_payload,
)


class BackupInfoArgs(ToolArguments):
    pass


class BackupExportArgs(ConfirmedArguments):
    pass


class BackupImportArgs(ConfirmedArguments):
    payload: dict[str, Any] = Field(
        description="Содержимое backup-файла панели: kind, version, data, secrets, checksum"
    )


def register(registry: McpToolRegistry) -> None:
    async def backup_info(ctx: ToolContext, args: BackupInfoArgs) -> dict:
        return backup_config(ctx.settings)

    async def backup_export(ctx: ToolContext, args: BackupExportArgs) -> dict:
        try:
            return await export_payload(
                ctx.db, resolve_secret_box(ctx), ctx.settings
            )
        except BackupError as exc:
            raise ApiError("invalid_backup", str(exc), 400) from exc

    async def backup_import(ctx: ToolContext, args: BackupImportArgs) -> dict:
        return await import_payload(
            ctx.db, resolve_secret_box(ctx), ctx.settings, args.payload
        )

    registry.register(
        ToolDefinition(
            name="backup_info",
            description="Возвращает, настроен ли backup панели и минимальную длину пароля",
            args_model=BackupInfoArgs,
            scope="backup:read",
            handler=backup_info,
        )
    )
    registry.register(
        ToolDefinition(
            name="backup_export",
            description=(
                "Возвращает полный backup панели: настройки и секреты, зашифрованные "
                "BACKUP_PASSPHRASE; требует confirm: true"
            ),
            args_model=BackupExportArgs,
            scope="backup:danger",
            handler=backup_export,
            dangerous=True,
            mask_result=False,
        )
    )
    registry.register(
        ToolDefinition(
            name="backup_import",
            description=(
                "Восстанавливает настройки панели из backup и переприменяет маршрутизацию; "
                "заменяет текущие сущности, требует confirm: true"
            ),
            args_model=BackupImportArgs,
            scope="backup:danger",
            handler=backup_import,
            dangerous=True,
        )
    )
