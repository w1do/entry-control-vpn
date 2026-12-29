from __future__ import annotations

from pydantic import Field

from app.mcp.pagination import paginate_sequence
from app.mcp.registry import (
    ConfirmedArguments,
    ListArguments,
    McpToolRegistry,
    ToolContext,
    ToolDefinition,
)
from app.services.auth import (
    change_password,
    get_primary_user,
    list_sessions,
)


class AuthPasswordChangeArgs(ConfirmedArguments):
    current_password: str = Field(
        min_length=1, max_length=256, description="Текущий пароль администратора"
    )
    new_password: str = Field(
        min_length=1, max_length=256, description="Новый пароль не короче 12 символов"
    )


class AuthSessionsListArgs(ListArguments):
    pass


def register(registry: McpToolRegistry) -> None:
    async def auth_password_change(ctx: ToolContext, args: AuthPasswordChangeArgs) -> dict:
        user = await get_primary_user(ctx.db)
        info, _ = await change_password(
            ctx.db,
            user,
            current_password=args.current_password,
            new_password=args.new_password,
            keep_session=None,
            actor=f"agent:{ctx.key_id}",
            ip=ctx.ip,
            user_agent=ctx.user_agent,
        )
        return info

    async def auth_sessions_list(ctx: ToolContext, args: AuthSessionsListArgs) -> dict:
        user = await get_primary_user(ctx.db)
        items = await list_sessions(ctx.db, user.id)
        return paginate_sequence(items, limit=args.limit, cursor=args.cursor)

    registry.register(
        ToolDefinition(
            name="auth_password_change",
            description=(
                "Меняет пароль администратора и завершает все cookie-сессии; "
                "требует confirm: true, при успехе нужен повторный вход в панель"
            ),
            args_model=AuthPasswordChangeArgs,
            scope="auth:write",
            handler=auth_password_change,
            dangerous=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="auth_sessions_list",
            description=(
                "Возвращает активные сессии администратора с IP, браузером и сроками, "
                "с курсорной пагинацией"
            ),
            args_model=AuthSessionsListArgs,
            scope="auth:read",
            handler=auth_sessions_list,
        )
    )
