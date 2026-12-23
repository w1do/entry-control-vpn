from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.services import cloudflare as cloudflare_service
from app.services import cloudflare_tunnels as tunnels_service
from tests.test_cloudflare_tunnels import FakeCloudflare


def test_endpoints_require_auth(client: TestClient) -> None:
    assert client.get("/api/v1/cloudflare-tunnels").status_code == 401
    assert client.get("/api/v1/cloudflare-tunnels/settings").status_code == 401
    assert client.get("/api/v1/cloudflare-tunnels/ports?server_id=1").status_code == 401
    assert client.post("/api/v1/cloudflare-tunnels/probe", json={}).status_code == 401
    assert client.post("/api/v1/cloudflare-tunnels/1/check").status_code == 401


def test_settings_are_saved_masked_and_audited(
    client: TestClient, auth: dict, monkeypatch
) -> None:
    fake = FakeCloudflare()
    monkeypatch.setattr(cloudflare_service, "CloudflareClient", lambda token: fake)
    monkeypatch.setattr(
        "app.services.cloudflare_tunnels.make_client", lambda token: fake
    )

    before = client.get("/api/v1/cloudflare-tunnels/settings")
    assert before.status_code == 200
    assert before.json()["configured"] is False
    assert before.json()["api_token_masked"] is None

    missing_csrf = client.put(
        "/api/v1/cloudflare-tunnels/settings",
        json={"api_token": "cf-token-abcd"},
    )
    assert missing_csrf.status_code == 403
    assert missing_csrf.json()["error"]["code"] == "csrf_failed"

    saved = client.put(
        "/api/v1/cloudflare-tunnels/settings",
        json={"api_token": "cf-token-abcd"},
        headers=auth["headers"],
    )
    assert saved.status_code == 200, saved.text
    payload = saved.json()
    assert payload["configured"] is True
    assert payload["api_token_masked"] == "****abcd"
    assert payload["zone_id"] == "zone-1"
    assert payload["token_valid"] is True
    assert "cf-token-abcd" not in saved.text

    fetched = client.get("/api/v1/cloudflare-tunnels/settings")
    assert fetched.status_code == 200
    assert fetched.json()["api_token_masked"] == "****abcd"
    assert "cf-token-abcd" not in fetched.text

    checked = client.post(
        "/api/v1/cloudflare-tunnels/settings/check", headers=auth["headers"]
    )
    assert checked.status_code == 200, checked.text

    events = client.get("/api/v1/events?kind=cloudflare_token_saved")
    assert events.status_code == 200
    assert "cf-token-abcd" not in events.text
    assert events.json()[0]["payload"]["api_token_last4"] == "abcd"


def test_invalid_token_is_rejected_without_storing(
    client: TestClient, auth: dict, monkeypatch
) -> None:
    fake = FakeCloudflare()

    async def fail() -> None:
        raise cloudflare_service.CloudflareError("invalid token")

    fake.verify_token = fail  # type: ignore[method-assign]
    monkeypatch.setattr(
        "app.services.cloudflare_tunnels.make_client", lambda token: fake
    )

    response = client.put(
        "/api/v1/cloudflare-tunnels/settings",
        json={"api_token": "cf-token-abcd"},
        headers=auth["headers"],
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "cloudflare_token_invalid"
    assert "cf-token-abcd" not in response.text

    state = client.get("/api/v1/cloudflare-tunnels/settings").json()
    assert state["configured"] is False


def test_create_and_tunnel_routes_validate_input(client: TestClient, auth: dict) -> None:
    empty = client.post(
        "/api/v1/cloudflare-tunnels",
        json={"name": "", "server_id": 1, "port": 8000},
        headers=auth["headers"],
    )
    assert empty.status_code == 400
    assert empty.json()["error"]["code"] == "invalid_name"

    bad_port = client.post(
        "/api/v1/cloudflare-tunnels",
        json={"name": "Test", "server_id": 1, "port": 22},
        headers=auth["headers"],
    )
    assert bad_port.status_code == 400
    assert bad_port.json()["error"]["code"] == "port_reserved"

    unknown = client.post(
        "/api/v1/cloudflare-tunnels",
        json={"name": "Test", "server_id": 999, "port": 8000},
        headers=auth["headers"],
    )
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "server_not_found"

    assert client.get("/api/v1/cloudflare-tunnels/999").status_code == 404
    assert client.get("/api/v1/cloudflare-tunnels/ports?server_id=999").status_code == 404
    assert client.get("/api/v1/cloudflare-tunnels/999/operations").status_code == 404
    assert (
        client.post(
            "/api/v1/cloudflare-tunnels/999/actions",
            json={"action": "pause"},
            headers=auth["headers"],
        ).status_code
        == 404
    )
    assert (
        client.request(
            "DELETE",
            "/api/v1/cloudflare-tunnels/999",
            json={"confirm_name": "Test"},
            headers=auth["headers"],
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/cloudflare-tunnels/999/cleanup", headers=auth["headers"]
        ).status_code
        == 404
    )


def test_create_runs_as_background_job(
    client: TestClient, auth: dict, monkeypatch
) -> None:
    from app.core.db import get_session_factory
    from app.models.servers import Server
    from app.models.tunnels import CloudflareSettings
    from app.services import ssh
    from tests.test_cloudflare_tunnels import FakeConnection

    fake = FakeCloudflare()
    conn = FakeConnection()
    monkeypatch.setattr(
        "app.services.cloudflare_tunnels.make_client", lambda token: fake
    )

    async def origin_answers(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 200, ""

    monkeypatch.setattr(
        "app.services.cloudflare_tunnels.probe_origin", origin_answers
    )

    async def fake_run(c, command, *, sudo=False, input_data=None, timeout=120):
        return await c.run(command)

    async def fake_put_text(c, path, content, *, mode=0o600, sudo=False, timeout=60):
        c.files[path] = content

    async def fake_connect(**kwargs):
        return conn

    monkeypatch.setattr(ssh, "run", fake_run)
    monkeypatch.setattr(ssh, "put_text", fake_put_text)
    monkeypatch.setattr(ssh, "connect", fake_connect)

    box = client.app.state.secret_box

    async def seed() -> int:
        async with get_session_factory()() as db:
            server = Server(
                name="api-node",
                host="203.0.113.77",
                ssh_user="root",
                auth_type="password",
                secret_enc=box.encrypt("ssh-password"),
                roles="entry",
                status="online",
            )
            db.add(server)
            await db.flush()
            db.add(
                CloudflareSettings(
                    id=1,
                    api_token_enc=box.encrypt("cf-token-abcd"),
                    api_token_last4="abcd",
                    zone_id="zone-1",
                    zone_name="example.com",
                    account_id="acc",
                    token_valid=True,
                )
            )
            await db.commit()
            return server.id

    server_id = client.portal.call(seed)
    created = client.post(
        "/api/v1/cloudflare-tunnels",
        json={"name": "API", "server_id": server_id, "port": 8000},
        headers=auth["headers"],
    )
    assert created.status_code == 202, created.text
    job_id = created.json()["job_id"]

    job: dict = {}
    for _ in range(200):
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in {"succeeded", "failed"}:
            break
        time.sleep(0.01)
    assert job["status"] == "succeeded", job.get("error")

    tunnels = client.get("/api/v1/cloudflare-tunnels").json()
    assert len(tunnels) == 1
    assert tunnels[0]["status"] == "active"
    assert tunnels[0]["url"] == "https://api.example.com"
    assert "cf-token-abcd" not in client.get("/api/v1/cloudflare-tunnels/settings").text


def test_check_endpoint_switches_status(client: TestClient, auth: dict, monkeypatch) -> None:
    from app.core.db import get_session_factory
    from app.models.servers import Server
    from app.models.tunnels import CloudflareServer, CloudflareSettings, CloudflareTunnel

    fake = FakeCloudflare()
    monkeypatch.setattr("app.services.cloudflare_tunnels.make_client", lambda token: fake)
    box = client.app.state.secret_box

    async def seed() -> int:
        async with get_session_factory()() as db:
            server = Server(
                name="check-node",
                host="203.0.113.88",
                ssh_user="root",
                auth_type="password",
                secret_enc=box.encrypt("ssh-password"),
                roles="entry",
                status="online",
            )
            db.add(server)
            await db.flush()
            db.add(
                CloudflareSettings(
                    id=1,
                    api_token_enc=box.encrypt("cf-token-abcd"),
                    api_token_last4="abcd",
                    zone_id="zone-1",
                    zone_name="example.com",
                    account_id="acc",
                    token_valid=True,
                )
            )
            service_row = CloudflareServer(
                server_id=server.id,
                cf_tunnel_id="tunnel-1",
                tunnel_name="panel-check-node",
                account_id="acc",
                token_enc=box.encrypt("{}"),
            )
            db.add(service_row)
            await db.flush()
            tunnel = CloudflareTunnel(
                server_id=server.id,
                cloudflare_server_id=service_row.id,
                name="API",
                slug="api",
                hostname="api.example.com",
                port=8000,
                status="active",
                zone_id="zone-1",
                cf_dns_record_id="dns-1",
            )
            db.add(tunnel)
            await db.commit()
            return tunnel.id

    tunnel_id = client.portal.call(seed)

    async def bad_gateway(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 502, "HTTP 502"

    monkeypatch.setattr(tunnels_service, "probe_origin", bad_gateway)
    degraded = client.post(
        f"/api/v1/cloudflare-tunnels/{tunnel_id}/check", headers=auth["headers"]
    )
    assert degraded.status_code == 200, degraded.text
    assert degraded.json()["tunnel"]["status"] == "degraded"
    assert "127.0.0.1:8000" in degraded.json()["tunnel"]["error"]

    async def origin_answers(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 200, ""

    monkeypatch.setattr(tunnels_service, "probe_origin", origin_answers)
    active = client.post(
        f"/api/v1/cloudflare-tunnels/{tunnel_id}/check", headers=auth["headers"]
    )
    assert active.status_code == 200, active.text
    assert active.json()["tunnel"]["status"] == "active"
    assert active.json()["tunnel"]["error"] is None
    assert "cf-token-abcd" not in active.text


def test_probe_endpoint_checks_port_over_ssh(
    client: TestClient, auth: dict, monkeypatch
) -> None:
    from app.core.db import get_session_factory
    from app.models.servers import Server
    from app.services import ssh
    from tests.test_cloudflare_tunnels import FakeConnection

    conn = FakeConnection()

    async def fake_run(c, command, *, sudo=False, input_data=None, timeout=120):
        if "curl -sS" in command:
            return ssh.SSHResult(7, "000", "curl: (7) Failed to connect")
        return await c.run(command)

    async def fake_connect(**kwargs):
        return conn

    monkeypatch.setattr(ssh, "run", fake_run)
    monkeypatch.setattr(ssh, "connect", fake_connect)
    box = client.app.state.secret_box

    async def seed() -> int:
        async with get_session_factory()() as db:
            server = Server(
                name="probe-node",
                host="203.0.113.89",
                ssh_user="root",
                auth_type="password",
                secret_enc=box.encrypt("ssh-password"),
                roles="entry",
                status="online",
            )
            db.add(server)
            await db.commit()
            return server.id

    server_id = client.portal.call(seed)
    response = client.post(
        "/api/v1/cloudflare-tunnels/probe",
        json={"server_id": server_id, "port": 8088},
        headers=auth["headers"],
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["port"] == 8088
    assert payload["reachable"] is False
    assert payload["http_code"] == 0
    assert payload["warnings"] == [
        "Порт 8088 не отвечает по HTTP — адрес вернёт 502, пока приложение не запущено"
    ]


def _wait_job(client: TestClient, job_id: int) -> dict:
    job: dict = {}
    for _ in range(300):
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in {"succeeded", "failed"}:
            break
        time.sleep(0.01)
    return job


def _seed_cloudflare(client: TestClient, monkeypatch, *, server: bool = True) -> dict:
    """Fake Cloudflare API + optional server row; returns ids used by the tests."""
    from app.core.db import get_session_factory
    from app.models.servers import Server
    from app.models.tunnels import CloudflareSettings
    from app.services import ssh
    from tests.test_cloudflare_tunnels import FakeCloudflare, FakeConnection

    fake = FakeCloudflare()
    conn = FakeConnection()
    monkeypatch.setattr(
        "app.services.cloudflare_tunnels.make_client", lambda token: fake
    )

    async def origin_answers(hostname, **kwargs):  # noqa: ARG001, ANN001
        return 200, ""

    monkeypatch.setattr(
        "app.services.cloudflare_tunnels.probe_origin", origin_answers
    )

    async def fake_run(c, command, *, sudo=False, input_data=None, timeout=120):
        return await c.run(command)

    async def fake_put_text(c, path, content, *, mode=0o600, sudo=False, timeout=60):
        c.files[path] = content

    async def fake_connect(**kwargs):
        return conn

    monkeypatch.setattr(ssh, "run", fake_run)
    monkeypatch.setattr(ssh, "put_text", fake_put_text)
    monkeypatch.setattr(ssh, "connect", fake_connect)

    box = client.app.state.secret_box

    async def seed() -> int | None:
        async with get_session_factory()() as db:
            server_id = None
            if server:
                row = Server(
                    name="api-node",
                    host="203.0.113.77",
                    ssh_user="root",
                    auth_type="password",
                    secret_enc=box.encrypt("ssh-password"),
                    roles="entry",
                    status="online",
                )
                db.add(row)
                await db.flush()
                server_id = row.id
            db.add(
                CloudflareSettings(
                    id=1,
                    api_token_enc=box.encrypt("cf-token-abcd"),
                    api_token_last4="abcd",
                    zone_id="zone-1",
                    zone_name="example.com",
                    account_id="acc",
                    token_valid=True,
                )
            )
            await db.commit()
            return server_id

    return {"fake": fake, "conn": conn, "server_id": client.portal.call(seed)}


def test_external_tunnel_endpoint_creates_awaiting_tunnel(
    client: TestClient, auth: dict, monkeypatch
) -> None:
    state = _seed_cloudflare(client, monkeypatch, server=False)
    state["fake"].connections = 0

    created = client.post(
        "/api/v1/cloudflare-tunnels",
        json={"name": "Ноутбук", "port": 8088},
        headers=auth["headers"],
    )
    assert created.status_code == 202, created.text
    payload = created.json()
    assert payload["tunnel"]["kind"] == "external"
    assert payload["tunnel"]["server_id"] is None
    assert payload["tunnel"]["config_src"] == "cloudflare"
    assert payload["tunnel"]["origin_url"] == "http://127.0.0.1:8088"

    job = _wait_job(client, payload["job_id"])
    assert job["status"] == "succeeded", job.get("error")

    tunnel = client.get(f"/api/v1/cloudflare-tunnels/{payload['tunnel']['id']}").json()
    assert tunnel["status"] == "awaiting_connector"
    assert tunnel["error"] is None
    assert tunnel["connectors"] == []
    assert tunnel["connections"] == 0
    assert tunnel["url"] == "https://noutbuk.example.com"


def test_connector_command_exposes_token_only_in_its_response(
    client: TestClient, auth: dict, monkeypatch
) -> None:
    state = _seed_cloudflare(client, monkeypatch, server=False)
    state["fake"].connections = 0
    created = client.post(
        "/api/v1/cloudflare-tunnels",
        json={"name": "Ноутбук", "port": 8088},
        headers=auth["headers"],
    )
    tunnel_id = created.json()["tunnel"]["id"]
    assert _wait_job(client, created.json()["job_id"])["status"] == "succeeded"
    token = state["fake"].tokens["tunnel-1"]

    no_csrf = client.post(f"/api/v1/cloudflare-tunnels/{tunnel_id}/connector-command")
    assert no_csrf.status_code == 403

    response = client.post(
        f"/api/v1/cloudflare-tunnels/{tunnel_id}/connector-command",
        headers=auth["headers"],
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["token"] == token
    assert payload["origin_url"] == "http://127.0.0.1:8088"
    assert payload["commands"]["docker"].endswith(f"--token {token}")
    assert payload["notes"]

    events = client.get("/api/v1/events?kind=cloudflare_tunnel_connector_command")
    assert events.status_code == 200
    assert token not in events.text
    assert events.json()[0]["payload"]["tunnel_id"] == tunnel_id

    operations = client.get(f"/api/v1/cloudflare-tunnels/{tunnel_id}/operations")
    assert operations.status_code == 200
    assert token not in operations.text
    assert token not in client.get("/api/v1/cloudflare-tunnels").text


def test_connectors_endpoints_add_and_remove(
    client: TestClient, auth: dict, monkeypatch
) -> None:
    from app.core.db import get_session_factory
    from app.models.servers import Server

    state = _seed_cloudflare(client, monkeypatch, server=True)
    box = client.app.state.secret_box

    async def seed_second() -> int:
        async with get_session_factory()() as db:
            row = Server(
                name="api-node-2",
                host="203.0.113.78",
                ssh_user="root",
                auth_type="password",
                secret_enc=box.encrypt("ssh-password"),
                roles="exit",
                status="online",
            )
            db.add(row)
            await db.commit()
            return row.id

    second_id = client.portal.call(seed_second)
    created = client.post(
        "/api/v1/cloudflare-tunnels",
        json={"name": "API", "server_id": state["server_id"], "port": 8000},
        headers=auth["headers"],
    )
    tunnel_id = created.json()["tunnel"]["id"]
    assert _wait_job(client, created.json()["job_id"])["status"] == "succeeded"

    listed = client.get(f"/api/v1/cloudflare-tunnels/{tunnel_id}/connectors")
    assert listed.status_code == 200
    assert [row["server_id"] for row in listed.json()["connectors"]] == [state["server_id"]]

    added = client.post(
        f"/api/v1/cloudflare-tunnels/{tunnel_id}/connectors",
        json={"server_id": second_id},
        headers=auth["headers"],
    )
    assert added.status_code == 202, added.text
    assert added.json()["server_id"] == second_id
    assert _wait_job(client, added.json()["job_id"])["status"] == "succeeded"

    listed = client.get(f"/api/v1/cloudflare-tunnels/{tunnel_id}/connectors").json()
    assert [(row["server_id"], row["status"]) for row in listed["connectors"]] == [
        (state["server_id"], "active"),
        (second_id, "active"),
    ]
    assert "/etc/cloudflared/token.env" in state["conn"].files

    removed = client.request(
        "DELETE",
        f"/api/v1/cloudflare-tunnels/{tunnel_id}/connectors/{second_id}",
        headers=auth["headers"],
    )
    assert removed.status_code == 202, removed.text
    assert _wait_job(client, removed.json()["job_id"])["status"] == "succeeded"
    listed = client.get(f"/api/v1/cloudflare-tunnels/{tunnel_id}/connectors").json()
    assert [row["server_id"] for row in listed["connectors"]] == [state["server_id"]]


def test_connector_endpoints_reject_local_tunnel(
    client: TestClient, auth: dict, monkeypatch
) -> None:
    from app.core.db import get_session_factory
    from app.models.tunnels import CloudflareServer, CloudflareTunnel

    state = _seed_cloudflare(client, monkeypatch, server=True)
    box = client.app.state.secret_box

    async def seed_local() -> int:
        async with get_session_factory()() as db:
            service_row = CloudflareServer(
                server_id=state["server_id"],
                cf_tunnel_id="tunnel-local",
                tunnel_name="panel-legacy",
                account_id="acc",
                token_enc=box.encrypt("{}"),
                config_src="local",
            )
            db.add(service_row)
            await db.flush()
            tunnel = CloudflareTunnel(
                server_id=state["server_id"],
                cloudflare_server_id=service_row.id,
                name="Старый",
                slug="staryy",
                hostname="staryy.example.com",
                port=8000,
                status="active",
                zone_id="zone-1",
            )
            db.add(tunnel)
            await db.commit()
            return tunnel.id

    tunnel_id = client.portal.call(seed_local)

    command = client.post(
        f"/api/v1/cloudflare-tunnels/{tunnel_id}/connector-command",
        headers=auth["headers"],
    )
    assert command.status_code == 409
    assert command.json()["error"]["code"] == "connector_not_supported"

    added = client.post(
        f"/api/v1/cloudflare-tunnels/{tunnel_id}/connectors",
        json={"server_id": state["server_id"]},
        headers=auth["headers"],
    )
    assert added.status_code == 409
    assert added.json()["error"]["code"] == "connector_not_supported"


def test_new_tunnel_endpoints_require_auth(client: TestClient) -> None:
    assert client.post("/api/v1/cloudflare-tunnels/1/connector-command").status_code == 401
    assert client.get("/api/v1/cloudflare-tunnels/1/connectors").status_code == 401
    assert client.post("/api/v1/cloudflare-tunnels/1/connectors", json={}).status_code == 401
    assert (
        client.request("DELETE", "/api/v1/cloudflare-tunnels/1/connectors/2").status_code
        == 401
    )
