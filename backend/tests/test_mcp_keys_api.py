from __future__ import annotations

import json

import httpx2

from app.mcp.keys import create_key
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD
from tests.mcp_support import running_app


async def test_mcp_keys_rest_list_requires_admin_and_hides_hashes(tmp_path) -> None:
    async with running_app(tmp_path) as (app, settings):
        token = await create_key("agent", ["servers:read"])
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
            unauthorized = await http_client.get("/api/v1/mcp-keys")
            assert unauthorized.status_code == 401
            login = await http_client.post(
                "/api/v1/auth/login",
                json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
            )
            assert login.status_code == 200, login.text
            response = await http_client.get("/api/v1/mcp-keys")
            assert response.status_code == 200, response.text
            keys = response.json()
            assert len(keys) == 1
            item = keys[0]
            assert set(item) == {
                "id",
                "name",
                "scopes",
                "created_at",
                "last_used_at",
                "revoked_at",
            }
            assert item["name"] == "agent"
            assert item["scopes"] == ["servers:read"]
            assert item["revoked_at"] is None
            serialized = json.dumps(keys, ensure_ascii=False)
            assert token not in serialized
            assert "key_hash" not in serialized
