from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.core.config import Settings
from app.main import create_app
from app.mcp.registry import McpToolRegistry
from tests.conftest import make_settings


@asynccontextmanager
async def running_app(
    tmp_path: Any,
    *,
    registry: McpToolRegistry | None = None,
    **overrides: Any,
) -> AsyncIterator[tuple[Any, Settings]]:
    settings = make_settings(tmp_path, **overrides)
    app = create_app(settings, mcp_registry=registry)
    async with app.router.lifespan_context(app):
        yield app, settings


@asynccontextmanager
async def mcp_session(app: Any, token: str) -> AsyncIterator[ClientSession]:
    headers = {"Authorization": f"Bearer {token}"}
    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        headers=headers,
    ) as http_client:
        async with streamable_http_client(
            "http://testserver/mcp",
            http_client=http_client,
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                yield session


def result_json(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None
    return result.structured_content
