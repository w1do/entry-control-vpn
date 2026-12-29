from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.authentication import AuthCredentials
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from app.core.db import get_session_factory
from app.core.security import sha256_hex, tokens_equal
from app.core.timeutils import utcnow
from app.models.mcp import McpKey
from app.services.rate_limit import SlidingWindowRateLimiter

_DUMMY_HASH = sha256_hex("invalid-mcp-key")


@dataclass(frozen=True)
class McpPrincipal:
    key_id: int
    name: str
    scopes: tuple[str, ...]


class McpAuthError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers or {}
        self.retry_after = retry_after


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def key_id_from_token(token: str) -> int | None:
    if not token.startswith("mcp_"):
        return None
    remainder = token[4:]
    key_id_part, separator, secret = remainder.partition("_")
    if not separator or not secret or not key_id_part.isdigit():
        return None
    return int(key_id_part)


async def authenticate_mcp(
    authorization: str | None,
    limiter: SlidingWindowRateLimiter,
) -> McpPrincipal:
    token = bearer_token(authorization)
    key_id = key_id_from_token(token) if token else None
    digest = sha256_hex(token) if token else _DUMMY_HASH
    if token is None or key_id is None:
        tokens_equal(digest, _DUMMY_HASH)
        raise McpAuthError(
            401,
            "unauthorized",
            "Требуется действующий MCP-ключ",
            headers={"WWW-Authenticate": "Bearer"},
        )
    async with get_session_factory()() as db:
        key = await db.get(McpKey, key_id)
        if key is None or key.revoked_at is not None:
            tokens_equal(digest, _DUMMY_HASH)
            raise McpAuthError(
                401,
                "unauthorized",
                "Требуется действующий MCP-ключ",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not tokens_equal(digest, key.key_hash):
            raise McpAuthError(
                401,
                "unauthorized",
                "Требуется действующий MCP-ключ",
                headers={"WWW-Authenticate": "Bearer"},
            )
        allowed, retry_after = limiter.allow(str(key.id))
        if not allowed:
            raise McpAuthError(
                429,
                "rate_limited",
                "Превышен лимит запросов MCP-ключа",
                headers={"Retry-After": str(retry_after)},
                retry_after=retry_after,
            )
        key.last_used_at = utcnow()
        scopes = tuple(str(scope) for scope in (key.scopes or []))
        name = key.name
        await db.commit()
    return McpPrincipal(key_id=key_id, name=name, scopes=scopes)


def principal_from_request(request: Any) -> McpPrincipal | None:
    scope = getattr(request, "scope", None)
    if not isinstance(scope, dict):
        return None
    principal = scope.get("mcp_principal")
    return principal if isinstance(principal, McpPrincipal) else None


class McpEndpoint:
    def __init__(
        self,
        session_manager: StreamableHTTPSessionManager,
        limiter: SlidingWindowRateLimiter,
    ) -> None:
        self.session_manager = session_manager
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.session_manager.handle_request(scope, receive, send)
            return
        headers = Headers(scope=scope)
        try:
            principal = await authenticate_mcp(headers.get("authorization"), self.limiter)
        except McpAuthError as exc:
            error: dict[str, Any] = {"code": exc.code, "message": exc.message}
            if exc.retry_after is not None:
                error["details"] = {"retry_after": exc.retry_after}
            response = JSONResponse({"error": error}, status_code=exc.status_code, headers=exc.headers)
            await response(scope, receive, send)
            return
        new_scope = dict(scope)
        new_scope["mcp_principal"] = principal
        access_token = AccessToken(
            token="",
            client_id=f"mcp-key-{principal.key_id}",
            scopes=list(principal.scopes),
        )
        new_scope["user"] = AuthenticatedUser(access_token)
        new_scope["auth"] = AuthCredentials(list(principal.scopes))
        await self.session_manager.handle_request(new_scope, receive, send)


def client_ip_from_request(request: Any) -> str | None:
    if not isinstance(request, Request):
        return None
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64] or None
    if request.client:
        return request.client.host[:64]
    return None


def user_agent_from_request(request: Any) -> str | None:
    if not isinstance(request, Request):
        return None
    value = request.headers.get("user-agent")
    return value[:512] if value else None
