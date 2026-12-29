from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError
from app.core.config import Settings
from app.core.crypto import SecretBox
from app.core.security import sha256_hex
from app.mcp.errors import error_payload, validation_error_payload
from app.mcp.masking import mask_secrets
from app.mcp.pagination import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT
from app.models.mcp import McpIdempotency
from app.services.audit import add_event

_ACTION_RANK = {"read": 0, "write": 1, "danger": 2}


class ToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListArguments(ToolArguments):
    limit: int = Field(
        default=DEFAULT_PAGE_LIMIT,
        ge=1,
        le=MAX_PAGE_LIMIT,
        description="Сколько записей вернуть на странице",
    )
    cursor: str | None = Field(
        default=None,
        description="Курсор следующей страницы из предыдущего ответа",
    )


class ConfirmedArguments(ToolArguments):
    confirm: bool = Field(
        default=False,
        description="Подтверждение опасного действия: передайте true",
    )


class CreateArguments(ToolArguments):
    idempotency_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Ключ идемпотенции: повтор с тем же ключом и аргументами вернёт сохранённый результат",
    )


@dataclass(frozen=True)
class ToolContext:
    key_id: int
    key_name: str
    scopes: tuple[str, ...]
    settings: Settings
    db: AsyncSession
    ip: str | None = None
    user_agent: str | None = None
    secret_box: SecretBox | None = None
    app_state: Any = None


@dataclass(frozen=True)
class ToolCallOutcome:
    payload: dict[str, Any]
    is_error: bool


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    args_model: type[BaseModel]
    scope: str
    handler: Callable[[ToolContext, Any], Awaitable[Any]]
    dangerous: bool = False
    idempotent: bool = False
    mask_result: bool = True
    audit_result: bool = True

    @property
    def mutates(self) -> bool:
        return self.scope.rsplit(":", 1)[-1] in {"write", "danger"}


def _split_scope(scope: str) -> tuple[str, str] | None:
    if ":" not in scope:
        return None
    domain, action = scope.split(":", 1)
    domain = domain.strip().lower()
    action = action.strip().lower()
    if not domain or not action:
        return None
    return domain, action


def scope_is_allowed(granted_scopes: tuple[str, ...] | list[str], required_scope: str) -> bool:
    required = _split_scope(required_scope)
    if required is None:
        return False
    required_domain, required_action = required
    required_rank = _ACTION_RANK.get(required_action)
    for granted_scope in granted_scopes:
        granted = _split_scope(granted_scope)
        if granted is None:
            continue
        granted_domain, granted_action = granted
        if not (granted_domain == "*" or required_domain == "*" or granted_domain == required_domain):
            continue
        if granted_action == "*":
            return True
        granted_rank = _ACTION_RANK.get(granted_action)
        if required_rank is not None and granted_rank is not None:
            if required_rank <= granted_rank:
                return True
            continue
        if granted_action == required_action:
            return True
    return False


def _canonical_args_hash(values: dict[str, Any]) -> str:
    raw = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return sha256_hex(raw)


class McpToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> ToolDefinition:
        if tool.name in self._tools:
            raise ValueError(f"Инструмент уже зарегистрирован: {tool.name}")
        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def all_tools(self) -> list[ToolDefinition]:
        return sorted(self._tools.values(), key=lambda tool: tool.name)

    def available_tools(self, scopes: tuple[str, ...] | list[str]) -> list[ToolDefinition]:
        return [tool for tool in self.all_tools() if scope_is_allowed(scopes, tool.scope)]

    def hidden_tools(self, scopes: tuple[str, ...] | list[str]) -> list[ToolDefinition]:
        return [tool for tool in self.all_tools() if not scope_is_allowed(scopes, tool.scope)]

    def input_schema(self, tool: ToolDefinition) -> dict[str, Any]:
        return tool.args_model.model_json_schema()

    async def _find_idempotency(
        self, ctx: ToolContext, tool_name: str, idempotency_key: str
    ) -> McpIdempotency | None:
        return await ctx.db.scalar(
            select(McpIdempotency).where(
                McpIdempotency.key_id == ctx.key_id,
                McpIdempotency.key == idempotency_key,
                McpIdempotency.tool == tool_name,
            )
        )

    async def _audit(
        self,
        ctx: ToolContext,
        tool: ToolDefinition,
        arguments: dict[str, Any],
        result_code: str,
        result: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "arguments": mask_secrets(arguments),
            "result_code": result_code,
        }
        if result is not None and tool.audit_result:
            payload["result"] = mask_secrets(result)
        add_event(
            ctx.db,
            kind=f"mcp.{tool.name}",
            actor=f"agent:{ctx.key_id}",
            ip=ctx.ip,
            user_agent=ctx.user_agent,
            payload=payload,
        )

    async def call(
        self,
        name: str,
        raw_arguments: Any,
        ctx: ToolContext,
    ) -> ToolCallOutcome:
        tool = self._tools.get(name)
        if tool is None:
            return ToolCallOutcome(
                error_payload("not_found", "Инструмент не найден", {"tool": name}),
                True,
            )
        if not scope_is_allowed(ctx.scopes, tool.scope):
            return ToolCallOutcome(
                error_payload(
                    "forbidden",
                    f"Недостаточно прав: требуется scope {tool.scope}",
                    {
                        "tool": name,
                        "required_scope": tool.scope,
                        "granted_scopes": list(ctx.scopes),
                    },
                ),
                True,
            )
        try:
            arguments_model = tool.args_model.model_validate(raw_arguments)
        except ValidationError as exc:
            return ToolCallOutcome(validation_error_payload(exc), True)
        values = arguments_model.model_dump(mode="json")
        if tool.dangerous and not bool(values.get("confirm")):
            return ToolCallOutcome(
                error_payload(
                    "confirmation_required",
                    "Требуется подтверждение опасного действия: передайте confirm: true",
                    {"tool": name, "required_argument": "confirm"},
                ),
                True,
            )
        idempotency_key = values.get("idempotency_key") if tool.idempotent else None
        args_hash_values = {
            key: value
            for key, value in values.items()
            if key not in {"idempotency_key", "confirm"}
        }
        args_hash = _canonical_args_hash(args_hash_values)
        if tool.idempotent and isinstance(idempotency_key, str) and idempotency_key:
            existing = await self._find_idempotency(ctx, tool.name, idempotency_key)
            if existing is not None:
                if existing.args_hash != args_hash:
                    return ToolCallOutcome(
                        error_payload(
                            "idempotency_conflict",
                            "Ключ идемпотенции уже использован с другими аргументами",
                            {"tool": name, "idempotency_key": idempotency_key},
                        ),
                        True,
                    )
                return ToolCallOutcome(existing.result_json, False)
        try:
            handler_result = await tool.handler(ctx, arguments_model)
        except ApiError as exc:
            await ctx.db.rollback()
            if tool.mutates:
                await self._audit(ctx, tool, values, exc.code)
                await ctx.db.commit()
            return ToolCallOutcome(error_payload(exc.code, exc.message, exc.details), True)
        except Exception:
            await ctx.db.rollback()
            raise
        if isinstance(handler_result, BaseModel):
            handler_result = handler_result.model_dump(mode="json")
        if handler_result is None:
            handler_result = {}
        if not isinstance(handler_result, dict):
            raise TypeError(f"Инструмент {tool.name} должен вернуть объект")
        result = mask_secrets(handler_result) if tool.mask_result else handler_result
        if tool.idempotent and isinstance(idempotency_key, str) and idempotency_key:
            ctx.db.add(
                McpIdempotency(
                    key=idempotency_key,
                    key_id=ctx.key_id,
                    tool=tool.name,
                    args_hash=args_hash,
                    result_json=result,
                )
            )
        if tool.mutates:
            await self._audit(ctx, tool, values, "ok", result)
        try:
            await ctx.db.commit()
        except IntegrityError:
            await ctx.db.rollback()
            if tool.idempotent and isinstance(idempotency_key, str) and idempotency_key:
                existing = await self._find_idempotency(ctx, tool.name, idempotency_key)
                if existing is not None and existing.args_hash == args_hash:
                    return ToolCallOutcome(existing.result_json, False)
                if existing is not None:
                    return ToolCallOutcome(
                        error_payload(
                            "idempotency_conflict",
                            "Ключ идемпотенции уже использован с другими аргументами",
                            {"tool": name, "idempotency_key": idempotency_key},
                        ),
                        True,
                    )
            raise
        return ToolCallOutcome(result, False)
