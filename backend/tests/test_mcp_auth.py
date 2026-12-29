from __future__ import annotations

import json

import httpx2
import pytest

from app.mcp.keys import create_key, list_keys, revoke_key
from tests.conftest import make_settings
from tests.mcp_support import mcp_session, result_json, running_app


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_mcp_requires_bearer_on_any_method(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
            for method in ("get", "post", "delete"):
                response = await getattr(http_client, method)("/mcp")
                assert response.status_code == 401
            response = await http_client.post(
                "/mcp",
                headers=_auth_headers("mcp_1_not-a-real-secret"),
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
            assert response.status_code == 401
            assert response.json()["error"]["code"] == "unauthorized"


async def test_mcp_valid_key_and_revoked_key(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        token = await create_key("agent", ["servers:read"])
        key_id = int(token.split("_", 2)[1])
        async with mcp_session(app, token) as session:
            tools = await session.list_tools()
            assert "capabilities" in {tool.name for tool in tools.tools}
            result = await session.call_tool("capabilities", {})
            assert result.is_error is False
            assert result_json(result)["key"]["id"] == key_id
        keys_before = await list_keys()
        listed = next(row for row in keys_before if row["id"] == key_id)
        assert listed["last_used_at"] is not None
        assert listed["active"] is True
        serialized = json.dumps(keys_before, ensure_ascii=False)
        assert token not in serialized
        assert "key_hash" not in serialized
        assert await revoke_key(key_id) is True
        keys_after = await list_keys()
        revoked = next(row for row in keys_after if row["id"] == key_id)
        assert revoked["active"] is False
        assert revoked["revoked_at"] is not None
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
            response = await http_client.post(
                "/mcp",
                headers=_auth_headers(token),
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
            assert response.status_code == 401


async def test_mcp_rate_limit_per_key(tmp_path) -> None:
    async with running_app(
        tmp_path,
        mcp_rate_limit_requests=2,
        mcp_rate_limit_window_seconds=60,
    ) as (app, settings):
        token_a = await create_key("agent-a", ["*:read"])
        token_b = await create_key("agent-b", ["*:read"])
        transport = httpx2.ASGITransport(app=app)
        body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
            for _ in range(2):
                response = await http_client.post("/mcp", headers=_auth_headers(token_a), json=body)
                assert response.status_code != 429
            limited = await http_client.post("/mcp", headers=_auth_headers(token_a), json=body)
            assert limited.status_code == 429
            assert limited.json()["error"]["code"] == "rate_limited"
            assert "retry-after" in {key.lower() for key in limited.headers}
            other = await http_client.post("/mcp", headers=_auth_headers(token_b), json=body)
            assert other.status_code != 429
            health = await http_client.get("/healthz")
            assert health.status_code == 200


async def test_cors_origins_from_settings(tmp_path) -> None:
    async with running_app(tmp_path, cors_origins=["https://panel.example.com"]) as (app, settings):
        assert settings.cors_origins == ["https://panel.example.com"]
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="https://panel.example.com") as http_client:
            response = await http_client.options(
                "/mcp",
                headers={
                    "Origin": "https://panel.example.com",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "authorization",
                },
            )
            assert response.status_code == 200
            assert response.headers["access-control-allow-origin"] == "https://panel.example.com"


def test_cors_origins_reject_wildcard_and_parse_string(tmp_path) -> None:
    with pytest.raises(ValueError):
        make_settings(tmp_path, cors_origins=["*"])
    settings = make_settings(tmp_path, cors_origins="https://a.example.com, https://b.example.com/")
    assert settings.cors_origins == ["https://a.example.com", "https://b.example.com"]


@pytest.mark.parametrize("stateless", [False, True])
async def test_mcp_stateful_and_stateless_sessions(tmp_path, stateless: bool) -> None:
    async with running_app(tmp_path, mcp_stateless=stateless) as (app, settings):
        token = await create_key("agent", ["*:read"])
        key_id = int(token.split("_", 2)[1])
        async with mcp_session(app, token) as session:
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            assert {"capabilities", "servers_list", "metrics_overview", "events_list"} <= names
            result = await session.call_tool("capabilities", {})
            assert result.is_error is False
            assert result_json(result)["key"]["id"] == key_id
