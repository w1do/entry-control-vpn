"""Cloudflare tunnel routes published from panel-managed servers.

Every server gets one remotely-managed Cloudflare tunnel (``config_src=cloudflare``):
ingress lives in Cloudflare, the node only runs ``cloudflared`` by connector
token, and each panel tunnel is an ingress route (hostname -> origin) plus a DNS
CNAME in the configured zone. A tunnel without a panel server is *external*: it
is created in Cloudflare and waits for a connector that the operator starts on a
computer or on any machine with the token from ``connector-command``.

Rows created by the first release keep ``config_src='local'`` (credentials.json
and ``/etc/cloudflared/config.yml`` on the node) and stay on the old code path so
they keep working and can still be deleted. Create/delete/cleanup/connector jobs
run in the background so the UI can follow the steps; pause/resume/stop are
synchronous.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.errors import ApiError
from app.core.crypto import SecretBox
from app.core.logging import get_logger
from app.core.timeutils import utcnow
from app.models.ops import Job, JobEvent
from app.models.servers import Server
from app.models.tunnels import (
    CloudflareConnector,
    CloudflareServer,
    CloudflareSettings,
    CloudflareTunnel,
)
from app.services import provisioning, ssh
from app.services.cloudflare import CloudflareClient, CloudflareError
from app.services.jobs import append_event, create_job, finish_job, job_to_dict, start_job
from app.services.provisioning import ProvisionError
from app.services.ssh import SSHConnectionError

log = get_logger("app.services.cloudflare_tunnels")

JOB_CREATE = "tunnel_create"
JOB_DELETE = "tunnel_delete"
JOB_CLEANUP = "tunnel_cleanup"
JOB_CONNECTOR_ADD = "tunnel_connector_add"
JOB_CONNECTOR_REMOVE = "tunnel_connector_remove"
JOB_TYPES = (JOB_CREATE, JOB_DELETE, JOB_CLEANUP, JOB_CONNECTOR_ADD, JOB_CONNECTOR_REMOVE)

STATUS_CREATING = "creating"
STATUS_ACTIVE = "active"
STATUS_DEGRADED = "degraded"
STATUS_AWAITING_CONNECTOR = "awaiting_connector"
STATUS_PAUSED = "paused"
STATUS_STOPPED = "stopped"
STATUS_DELETING = "deleting"
STATUS_CLEANUP_REQUIRED = "cleanup_required"

KIND_SERVER = "server"
KIND_EXTERNAL = "external"

CONFIG_SRC_LOCAL = "local"
CONFIG_SRC_REMOTE = "cloudflare"

CONNECTOR_INSTALLING = "installing"
CONNECTOR_ACTIVE = "active"
CONNECTOR_FAILED = "failed"
CONNECTOR_REMOVING = "removing"

MIN_PORT = 1024
MAX_PORT = 65535

# A tunnel is written into cloudflared ingress while it is published: ``degraded``
# only describes the origin behind a published route, so it stays in the config.
# ``awaiting_connector`` is published too — the ingress is already in Cloudflare,
# only the connector on the machine is still missing.
PUBLISHED_STATUSES = (STATUS_ACTIVE, STATUS_DEGRADED, STATUS_AWAITING_CONNECTOR)
CHECKABLE_STATUSES = PUBLISHED_STATUSES

# Post-flight: the public address is only "active" when the connector is
# registered in Cloudflare and the origin answers through the tunnel.
CONNECTOR_WAIT_SECONDS = 20.0
CONNECTOR_POLL_SECONDS = 2.0
ORIGIN_TIMEOUT_SECONDS = 10.0
ORIGIN_ATTEMPTS = 3
ORIGIN_RETRY_SECONDS = 1.0
REFRESH_INTERVAL_SECONDS = 300

_TRANSLIT = str.maketrans(
    {
        "а": "a",
        "б": "b",
        "в": "v",
        "г": "g",
        "д": "d",
        "е": "e",
        "ё": "e",
        "ж": "zh",
        "з": "z",
        "и": "i",
        "й": "y",
        "к": "k",
        "л": "l",
        "м": "m",
        "н": "n",
        "о": "o",
        "п": "p",
        "р": "r",
        "с": "s",
        "т": "t",
        "у": "u",
        "ф": "f",
        "х": "kh",
        "ц": "ts",
        "ч": "ch",
        "ш": "sh",
        "щ": "sch",
        "ъ": "",
        "ы": "y",
        "ь": "",
        "э": "e",
        "ю": "yu",
        "я": "ya",
    }
)


def make_client(token: str) -> CloudflareClient:
    """Factory kept separate so tests can replace the Cloudflare API client."""
    return CloudflareClient(token)


def mask_token(last4: str | None) -> str | None:
    return f"****{last4}" if last4 else "****"


def settings_to_dict(row: CloudflareSettings | None) -> dict[str, Any]:
    return {
        "configured": bool(row and row.api_token_enc),
        "api_token_masked": mask_token(row.api_token_last4) if row and row.api_token_enc else None,
        "token_valid": row.token_valid if row else None,
        "zone_id": row.zone_id if row else None,
        "zone_name": row.zone_name if row else None,
        "account_id": row.account_id if row else None,
        "last_checked_at": row.last_checked_at.isoformat() if row and row.last_checked_at else None,
        "last_error": row.last_error if row else None,
    }


async def get_settings(db: AsyncSession) -> dict[str, Any]:
    return settings_to_dict(await db.get(CloudflareSettings, 1))


def tunnel_kind(tunnel: CloudflareTunnel) -> str:
    """``external`` when the tunnel has no panel server, ``server`` otherwise."""
    return KIND_EXTERNAL if tunnel.server_id is None else KIND_SERVER


def origin_url(tunnel: CloudflareTunnel) -> str:
    """Address ``cloudflared`` forwards to: the explicit origin or 127.0.0.1:port."""
    url = (tunnel.origin_url or "").strip()
    if url:
        return url
    if tunnel.port:
        return f"http://127.0.0.1:{tunnel.port}"
    return ""


def tunnel_to_dict(
    tunnel: CloudflareTunnel,
    server_name: str | None = None,
    *,
    config_src: str = CONFIG_SRC_REMOTE,
    connectors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": tunnel.id,
        "name": tunnel.name,
        "slug": tunnel.slug,
        "kind": tunnel_kind(tunnel),
        "config_src": config_src,
        "hostname": tunnel.hostname,
        "url": f"https://{tunnel.hostname}" if tunnel.hostname else None,
        "server_id": tunnel.server_id,
        "server_name": server_name,
        "port": tunnel.port,
        "origin_url": origin_url(tunnel),
        "status": tunnel.status,
        "error": tunnel.error,
        "connections": tunnel.connections,
        "connectors": connectors or [],
        "created_at": tunnel.created_at.isoformat() if tunnel.created_at else None,
        "updated_at": tunnel.updated_at.isoformat() if tunnel.updated_at else None,
    }


async def tunnel_view(db: AsyncSession, tunnel: CloudflareTunnel) -> dict[str, Any]:
    """API payload of a tunnel: server name, ``config_src`` and its connectors."""
    server_name = None
    if tunnel.server_id is not None:
        server = await db.get(Server, tunnel.server_id)
        server_name = server.name if server else None
    service = await _service_for_tunnel(db, tunnel)
    config_src = service.config_src if service is not None else CONFIG_SRC_REMOTE
    connectors = await connector_rows(db, service)
    return tunnel_to_dict(tunnel, server_name, config_src=config_src, connectors=connectors)


async def connector_rows(
    db: AsyncSession, service: CloudflareServer | None
) -> list[dict[str, Any]]:
    """Connectors of one Cloudflare tunnel, main server first."""
    if service is None or service.id is None:
        return []
    result = await db.execute(
        select(CloudflareConnector, Server.name)
        .join(Server, Server.id == CloudflareConnector.server_id, isouter=True)
        .where(CloudflareConnector.cf_server_id == service.id)
        .order_by(CloudflareConnector.id)
    )
    return [
        {
            "server_id": connector.server_id,
            "server_name": server_name,
            "status": connector.status,
            "last_error": connector.last_error,
        }
        for connector, server_name in result.all()
    ]


def slugify(value: str, *, limit: int = 40) -> str:
    text = value.strip().lower().translate(_TRANSLIT)
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)[:limit].strip("-")
    return text or "tunnel"


def _tunnel_name(server: Server) -> str:
    return f"panel-{slugify(server.name, limit=40)}-{server.id}"[:64]


def _external_tunnel_name(tunnel: CloudflareTunnel) -> str:
    """Cloudflare name of a tunnel that has no panel server."""
    return f"panel-ext-{slugify(tunnel.slug, limit=40)}"[:64]


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, ApiError):
        text = exc.message
    elif isinstance(exc, (ProvisionError, CloudflareError, SSHConnectionError)):
        text = getattr(exc, "message", None) or str(exc)
    else:
        text = str(exc) or exc.__class__.__name__
    return text[:2000]


async def _close(conn: Any) -> None:
    if conn is None:
        return
    try:
        conn.close()
    except Exception:  # noqa: BLE001 - best effort
        pass
    wait_closed = getattr(conn, "wait_closed", None)
    if wait_closed is not None:
        try:
            await wait_closed()
        except Exception:  # noqa: BLE001 - best effort
            pass


def _credentials(server: Server, box: SecretBox) -> tuple[str | None, str | None]:
    if not server.secret_enc:
        raise ApiError("ssh_credentials_missing", "У сервера не сохранены SSH-доступы", 400)
    raw = box.decrypt(server.secret_enc)
    if server.auth_type == "key":
        return None, raw
    return raw, None


async def _connect(server: Server, box: SecretBox) -> Any:
    password, private_key = _credentials(server, box)
    try:
        return await ssh.connect(
            host=server.host,
            port=server.ssh_port,
            username=server.ssh_user,
            password=password,
            private_key=private_key,
            known_host_key=None,
        )
    except SSHConnectionError as exc:
        raise ApiError(exc.code, exc.message, 502) from exc


async def _stored_token(db: AsyncSession, box: SecretBox) -> tuple[CloudflareSettings, str]:
    row = await db.get(CloudflareSettings, 1)
    if row is None or not row.api_token_enc:
        raise ApiError(
            "cloudflare_token_missing",
            "API-токен Cloudflare не задан. Сохраните его в настройках раздела «Туннели»",
            400,
        )
    try:
        token = box.decrypt(row.api_token_enc)
    except ValueError as exc:
        raise ApiError(
            "cloudflare_token_invalid",
            "Не удалось расшифровать API-токен Cloudflare. Сохраните его заново",
            400,
        ) from exc
    return row, token


async def _load_context(
    db: AsyncSession, box: SecretBox, *, require_valid: bool = True
) -> tuple[CloudflareSettings, str]:
    row, token = await _stored_token(db, box)
    if require_valid and row.token_valid is False:
        raise ApiError(
            "cloudflare_token_invalid",
            "API-токен Cloudflare недействителен. Проверьте его в настройках",
            400,
        )
    if not (row.zone_id and row.zone_name and row.account_id):
        raise ApiError(
            "cloudflare_zone_missing",
            "Для токена не выбрана DNS-зона Cloudflare. Пересохраните токен в настройках",
            400,
        )
    return row, token


async def save_settings(
    db: AsyncSession, box: SecretBox, payload: dict[str, Any]
) -> dict[str, Any]:
    row = await db.get(CloudflareSettings, 1)
    supplied = payload.get("api_token")
    if supplied is not None:
        token = str(supplied).strip()
        if not token:
            raise ApiError("cloudflare_token_missing", "Укажите API-токен Cloudflare", 400)
    elif row is not None and row.api_token_enc:
        token = box.decrypt(row.api_token_enc)
    else:
        raise ApiError("cloudflare_token_missing", "Укажите API-токен Cloudflare", 400)

    zone_id = str(payload.get("zone_id") or "").strip() or (row.zone_id if row else None)
    client = make_client(token)
    try:
        await client.verify_token()
        zones = await client.list_zones()
    except CloudflareError as exc:
        raise ApiError(
            "cloudflare_token_invalid",
            f"Cloudflare отклонил токен: {exc.message}",
            400,
        ) from exc

    zone: dict[str, Any] | None = None
    if zone_id:
        zone = next((item for item in zones if item.get("id") == zone_id), None)
        if zone is None:
            try:
                zone = await client.get_zone(zone_id)
            except CloudflareError as exc:
                raise ApiError(
                    "cloudflare_zone_not_found",
                    f"Зона Cloudflare недоступна токену: {exc.message}",
                    400,
                ) from exc
    if zone is None and zones:
        zone = zones[0]
    if zone is None:
        raise ApiError(
            "cloudflare_zone_not_found",
            "У токена нет доступных DNS-зон Cloudflare. Добавьте зону в аккаунт",
            400,
        )

    account = zone.get("account") or {}
    account_id = account.get("id")
    if not account_id:
        try:
            detail = await client.get_zone(str(zone["id"]))
        except CloudflareError as exc:
            raise ApiError(
                "cloudflare_zone_not_found",
                f"Не удалось прочитать аккаунт зоны: {exc.message}",
                400,
            ) from exc
        account_id = (detail.get("account") or {}).get("id")
    if not account_id:
        raise ApiError(
            "cloudflare_zone_not_found",
            "Не удалось определить аккаунт Cloudflare для выбранной зоны",
            400,
        )

    if row is None:
        row = CloudflareSettings(id=1)
        db.add(row)
    row.api_token_enc = box.encrypt(token)
    row.api_token_last4 = token[-4:]
    row.zone_id = str(zone["id"])
    row.zone_name = str(zone.get("name") or "")
    row.account_id = str(account_id)
    row.token_valid = True
    row.last_checked_at = utcnow()
    row.last_error = None
    row.updated_at = utcnow()
    await db.commit()
    return settings_to_dict(row)


async def check_settings(db: AsyncSession, box: SecretBox) -> dict[str, Any]:
    row, token = await _stored_token(db, box)
    try:
        await make_client(token).verify_token()
    except CloudflareError as exc:
        row.token_valid = False
        row.last_checked_at = utcnow()
        row.last_error = _error_text(exc)[:400]
        await db.commit()
        raise ApiError(
            "cloudflare_token_invalid",
            f"Cloudflare отклонил токен: {exc.message}",
            400,
        ) from exc
    row.token_valid = True
    row.last_checked_at = utcnow()
    row.last_error = None
    await db.commit()
    return settings_to_dict(row)


async def discover_ports(db: AsyncSession, box: SecretBox, server_id: int) -> dict[str, Any]:
    server = await db.get(Server, server_id)
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    conn = await _connect(server, box)
    try:
        ports, filtered = await provisioning.list_listening_ports(conn)
    except (ProvisionError, SSHConnectionError) as exc:
        raise ApiError("ssh_command_failed", _error_text(exc), 502) from exc
    finally:
        await _close(conn)
    warnings = []
    if not ports:
        warnings.append(
            "Подходящих слушающих портов не найдено — введите порт вручную"
        )
    return {
        "server_id": server.id,
        "ports": ports,
        "filtered": filtered,
        "warnings": warnings,
    }


async def probe_port(
    db: AsyncSession, box: SecretBox, payload: dict[str, Any]
) -> dict[str, Any]:
    """Pre-flight: does the application answer HTTP on ``127.0.0.1:<port>``?"""
    try:
        server_id = int(payload.get("server_id"))
        port = int(payload.get("port"))
    except (TypeError, ValueError) as exc:
        raise ApiError("invalid_request", "Нужны server_id и port", 400) from exc
    if not 0 < port <= MAX_PORT:
        raise ApiError("invalid_port", f"Порт должен быть в диапазоне 1–{MAX_PORT}", 400)
    server = await db.get(Server, server_id)
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    conn = await _connect(server, box)
    try:
        code, detail = await provisioning.probe_local_http(conn, port)
    except (ProvisionError, SSHConnectionError) as exc:
        raise ApiError("ssh_command_failed", _error_text(exc), 502) from exc
    finally:
        await _close(conn)
    reachable = 0 < code < 500
    warnings: list[str] = []
    if not reachable:
        warnings.append(
            f"Порт {port} не отвечает по HTTP — адрес вернёт 502, пока приложение не запущено"
        )
    return {
        "server_id": server.id,
        "port": port,
        "http_code": code,
        "reachable": reachable,
        "detail": detail,
        "warnings": warnings,
    }


async def list_tunnels(db: AsyncSession) -> list[dict[str, Any]]:
    tunnels = list(
        (await db.scalars(select(CloudflareTunnel).order_by(CloudflareTunnel.id.desc()))).all()
    )
    return [await tunnel_view(db, tunnel) for tunnel in tunnels]


async def get_tunnel(db: AsyncSession, tunnel_id: int) -> CloudflareTunnel:
    tunnel = await db.get(CloudflareTunnel, tunnel_id)
    if tunnel is None:
        raise ApiError("tunnel_not_found", "Туннель не найден", 404)
    return tunnel


async def probe_origin(
    hostname: str,
    *,
    timeout: float = ORIGIN_TIMEOUT_SECONDS,
    attempts: int = ORIGIN_ATTEMPTS,
) -> tuple[int | None, str]:
    """GET ``https://<hostname>/`` through Cloudflare; ``(HTTP code, error text)``.

    ``code`` is ``None`` when no HTTP response came back at all (DNS, TLS,
    timeout). This function is module level so tests can replace the network call.
    """
    code: int | None = None
    last_error = ""
    for attempt in range(max(attempts, 1)):
        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False
            ) as client:
                response = await client.get(f"https://{hostname}/")
        except httpx.HTTPError as exc:
            code = None
            last_error = f"{exc.__class__.__name__}: {exc}"[:200]
        else:
            code = response.status_code
            if code < 500:
                return code, ""
            last_error = f"HTTP {code}"
        if attempt + 1 < attempts:
            await asyncio.sleep(ORIGIN_RETRY_SECONDS)
    return code, last_error


async def _wait_for_connector(
    client: CloudflareClient,
    account_id: str,
    tunnel_id: str,
    *,
    timeout: float,
) -> tuple[int, str]:
    """Wait until Cloudflare reports a live connector; ``(count, detail)``."""
    deadline = time.monotonic() + max(timeout, 0.0)
    detail = "нет данных от Cloudflare"
    while True:
        try:
            data = await client.get_tunnel(account_id, tunnel_id)
        except CloudflareError as exc:
            detail = f"Cloudflare API: {exc.message}"
        else:
            connections = data.get("connections") or []
            if connections:
                return len(connections), ""
            status = str(data.get("status") or "unknown")
            detail = f"статус туннеля Cloudflare «{status}», коннекторов нет"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return 0, detail
        await asyncio.sleep(min(CONNECTOR_POLL_SECONDS, remaining))


async def _verify_tunnel(
    db: AsyncSession,
    box: SecretBox,
    tunnel: CloudflareTunnel,
    *,
    connector_wait: float,
    probe_attempts: int,
) -> tuple[str, str | None, int | None]:
    """Return ``(status, error, connections)`` for a published tunnel.

    ``active`` means the connector is registered in Cloudflare *and* the public
    address answers with a non-5xx HTTP code. An *external* tunnel without a
    connector is ``awaiting_connector`` (not an error: the operator still has to
    start ``cloudflared`` on their machine); a server tunnel without one is
    ``degraded``. Anything else is ``degraded`` with an operator-facing
    explanation; the tunnel itself is never removed here.
    """
    if not tunnel.hostname:
        return STATUS_DEGRADED, "У туннеля нет HTTPS-адреса", None
    settings_row, token = await _load_context(db, box, require_valid=False)
    service = await _service_for_tunnel(db, tunnel)
    cf_tunnel_id = service.cf_tunnel_id if service else None
    account_id = (service.account_id if service else None) or settings_row.account_id or ""
    if service is None or not cf_tunnel_id or not account_id:
        return (
            STATUS_DEGRADED,
            "Туннель Cloudflare не создан: cloudflared не сможет подключиться",
            None,
        )

    external = service.server_id is None
    connections, detail = await _wait_for_connector(
        make_client(token), account_id, cf_tunnel_id, timeout=connector_wait
    )
    if not connections:
        if external:
            return STATUS_AWAITING_CONNECTOR, None, 0
        return (
            STATUS_DEGRADED,
            (
                f"cloudflared не подключён к туннелю Cloudflare ({detail}). "
                "Проверьте systemctl status cloudflared на узле"
            ),
            0,
        )

    code, transport_error = await probe_origin(tunnel.hostname, attempts=probe_attempts)
    if code is None:
        return (
            STATUS_DEGRADED,
            (
                f"Адрес https://{tunnel.hostname} не отвечает: {transport_error}. "
                "Проверьте DNS-запись и cloudflared"
            ),
            connections,
        )
    if code >= 500:
        if external:
            return (
                STATUS_DEGRADED,
                (
                    f"Origin {origin_url(tunnel)} не отвечает: HTTP {code}. "
                    f"Запустите приложение на {origin_url(tunnel)}"
                ),
                connections,
            )
        return (
            STATUS_DEGRADED,
            (
                f"Origin не отвечает на порту {tunnel.port} узла: HTTP {code}. "
                f"Запустите приложение на 127.0.0.1:{tunnel.port}"
            ),
            connections,
        )
    return STATUS_ACTIVE, None, connections


async def check_tunnel(
    db: AsyncSession, box: SecretBox, tunnel_id: int
) -> CloudflareTunnel:
    """Re-run the availability check and move the tunnel between active/degraded."""
    tunnel = await get_tunnel(db, tunnel_id)
    if tunnel.status not in CHECKABLE_STATUSES:
        raise ApiError(
            "invalid_state",
            "Проверить можно только опубликованный туннель (active, degraded, "
            "awaiting_connector): создание, удаление, пауза и остановка проверяются отдельно",
            409,
        )
    status, error, connections = await _verify_tunnel(
        db, box, tunnel, connector_wait=CONNECTOR_WAIT_SECONDS, probe_attempts=ORIGIN_ATTEMPTS
    )
    tunnel.status = status
    tunnel.error = error
    tunnel.connections = connections
    await _sync_primary_connector(db, tunnel, status, connections)
    await db.commit()
    return tunnel


async def refresh_tunnel_statuses(db: AsyncSession, box: SecretBox) -> dict[str, int]:
    """Periodic check of active/degraded tunnels; never raises on API/token problems."""
    tunnels = list(
        (
            await db.scalars(
                select(CloudflareTunnel)
                .where(CloudflareTunnel.status.in_(PUBLISHED_STATUSES))
                .order_by(CloudflareTunnel.id)
            )
        ).all()
    )
    summary = {
        "checked": 0,
        "active": 0,
        "degraded": 0,
        "awaiting_connector": 0,
        "skipped": 0,
    }
    for tunnel in tunnels:
        try:
            status, error, connections = await _verify_tunnel(
                db, box, tunnel, connector_wait=0.0, probe_attempts=1
            )
        except Exception as exc:  # noqa: BLE001 - one bad tunnel must not stop the loop
            summary["skipped"] += 1
            log.warning(
                "cloudflare_tunnel_check_skipped",
                extra={"data": {"tunnel_id": tunnel.id, "error": _error_text(exc)[:200]}},
            )
            continue
        summary["checked"] += 1
        summary[status] += 1
        if (
            tunnel.status != status
            or tunnel.error != error
            or tunnel.connections != connections
        ):
            tunnel.status = status
            tunnel.error = error
            tunnel.connections = connections
        await _sync_primary_connector(db, tunnel, status, connections)
    await db.commit()
    return summary


def _validate_origin(value: Any) -> str | None:
    """Validate an optional ``origin_url`` (``http(s)://host[:port][/path]``)."""
    text = str(value or "").strip()
    if not text:
        return None
    if any(char.isspace() for char in text):
        raise ApiError("invalid_origin_url", "origin_url не должен содержать пробелов", 400)
    parsed = urlsplit(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ApiError(
            "invalid_origin_url",
            "origin_url должен быть http:// или https:// адресом, например "
            "http://127.0.0.1:8088",
            400,
        )
    return text.rstrip("/")


async def create_tunnel(
    db: AsyncSession, box: SecretBox, payload: dict[str, Any]
) -> tuple[CloudflareTunnel, Job]:
    """Register a tunnel and queue ``tunnel_create``.

    ``server_id`` makes it a server tunnel (cloudflared is installed over SSH by
    connector token); ``server_id=null`` makes it external — the CF tunnel, DNS
    and ingress are created, and the operator starts the connector wherever the
    application runs.
    """
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ApiError("invalid_name", "Укажите имя туннеля", 400)
    if len(name) > 128:
        raise ApiError("invalid_name", "Имя туннеля длиннее 128 символов", 400)
    try:
        port = int(payload.get("port"))
    except (TypeError, ValueError) as exc:
        raise ApiError("invalid_request", "Нужен port", 400) from exc
    raw_server_id = payload.get("server_id")
    server_id = None
    if raw_server_id not in (None, ""):
        try:
            server_id = int(raw_server_id)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_request", "server_id должен быть числом или null", 400) from exc
    origin = _validate_origin(payload.get("origin_url"))

    # A published panel port belongs to a node, so the reserved range stays
    # closed for server tunnels; an external tunnel points at the operator's own
    # machine and is not constrained that way.
    if server_id is not None and port < MIN_PORT and origin is None:
        raise ApiError(
            "port_reserved",
            f"Порт {port} системный: публиковать можно порты {MIN_PORT}–{MAX_PORT}",
            400,
        )
    if port > MAX_PORT:
        raise ApiError("invalid_port", f"Порт должен быть не больше {MAX_PORT}", 400)
    if port < 1:
        raise ApiError("invalid_port", "Порт должен быть в диапазоне 1–65535", 400)

    server: Server | None = None
    if server_id is not None:
        server = await db.get(Server, server_id)
        if server is None:
            raise ApiError("server_not_found", "Сервер не найден", 404)
        if server.status in {"delete_pending", "deleting", "uninstalled"}:
            raise ApiError("server_unavailable", "Сервер удаляется", 409)
    settings_row, _ = await _load_context(db, box)

    scope = (
        CloudflareTunnel.server_id.is_(None)
        if server_id is None
        else CloudflareTunnel.server_id == server_id
    )
    existing_names = (
        await db.scalars(
            select(CloudflareTunnel.name).where(scope)
        )
    ).all()
    if any(existing.lower() == name.lower() for existing in existing_names):
        raise ApiError(
            "tunnel_name_taken",
            "Туннель с таким именем уже есть на этом сервере"
            if server_id is not None
            else "Внешний туннель с таким именем уже есть",
            409,
        )

    base = slugify(name)
    slug = base
    suffix = 1
    while await db.scalar(select(CloudflareTunnel.id).where(CloudflareTunnel.slug == slug)):
        suffix += 1
        slug = f"{base}-{suffix}"[:64]
    hostname = f"{slug}.{settings_row.zone_name}"
    tunnel = CloudflareTunnel(
        server_id=server_id,
        name=name,
        slug=slug,
        hostname=hostname,
        port=port,
        origin_url=origin,
        status=STATUS_CREATING,
        zone_id=settings_row.zone_id,
    )
    db.add(tunnel)
    await db.flush()
    job = await create_job(
        db,
        JOB_CREATE,
        server_id=server_id,
        payload={"tunnel_id": tunnel.id, "action": "create"},
    )
    await append_event(db, job.id, step="queued", message=f"Создание туннеля «{name}»")
    await db.commit()
    return tunnel, job


async def request_delete(
    db: AsyncSession, tunnel_id: int, payload: dict[str, Any]
) -> tuple[CloudflareTunnel, Job]:
    tunnel = await db.get(CloudflareTunnel, tunnel_id)
    if tunnel is None:
        raise ApiError("tunnel_not_found", "Туннель не найден", 404)
    confirm = str(payload.get("confirm_name") or "")
    if confirm != tunnel.name:
        raise ApiError(
            "confirm_mismatch",
            "Введите точное имя туннеля для подтверждения удаления",
            400,
        )
    if tunnel.status == STATUS_DELETING:
        raise ApiError("invalid_state", "Удаление уже выполняется", 409)
    if tunnel.status == STATUS_CREATING:
        raise ApiError("invalid_state", "Создание туннеля ещё выполняется", 409)
    tunnel.status = STATUS_DELETING
    tunnel.error = None
    job = await create_job(
        db,
        JOB_DELETE,
        server_id=tunnel.server_id,
        payload={"tunnel_id": tunnel.id, "action": "delete"},
    )
    await db.commit()
    return tunnel, job


async def request_cleanup(db: AsyncSession, tunnel_id: int) -> tuple[CloudflareTunnel, Job]:
    tunnel = await db.get(CloudflareTunnel, tunnel_id)
    if tunnel is None:
        raise ApiError("tunnel_not_found", "Туннель не найден", 404)
    if tunnel.status != STATUS_CLEANUP_REQUIRED:
        raise ApiError("cleanup_not_required", "Туннель не требует очистки", 409)
    tunnel.status = STATUS_DELETING
    tunnel.error = None
    job = await create_job(
        db,
        JOB_CLEANUP,
        server_id=tunnel.server_id,
        payload={"tunnel_id": tunnel.id, "action": "cleanup"},
    )
    await db.commit()
    return tunnel, job


async def _active_routes(
    db: AsyncSession, server_id: int, *, exclude_id: int | None = None
) -> list[CloudflareTunnel]:
    stmt = select(CloudflareTunnel).where(
        CloudflareTunnel.server_id == server_id,
        CloudflareTunnel.status.in_(PUBLISHED_STATUSES),
    )
    if exclude_id is not None:
        stmt = stmt.where(CloudflareTunnel.id != exclude_id)
    return list((await db.scalars(stmt.order_by(CloudflareTunnel.id))).all())


def _ingress(routes: Iterable[tuple[str, str]]) -> list[dict[str, Any]]:
    """Ingress rules for a remotely-managed tunnel; last rule is the 404 catch-all."""
    ingress: list[dict[str, Any]] = [
        {"hostname": hostname, "service": service} for hostname, service in routes
    ]
    ingress.append({"service": "http_status:404"})
    return ingress


async def _remote_routes(
    db: AsyncSession,
    service: CloudflareServer,
    *,
    include_id: int | None = None,
    exclude_id: int | None = None,
) -> list[tuple[str, str]]:
    """Published routes of one remotely-managed tunnel as ``(hostname, service)``."""
    state = CloudflareTunnel.status.in_(PUBLISHED_STATUSES)
    if include_id is not None:
        state = or_(state, CloudflareTunnel.id == include_id)
    scope = (
        CloudflareTunnel.cloudflare_server_id == service.id
        if service.server_id is None
        else CloudflareTunnel.server_id == service.server_id
    )
    stmt = select(CloudflareTunnel).where(scope, state)
    if exclude_id is not None:
        stmt = stmt.where(CloudflareTunnel.id != exclude_id)
    rows = list((await db.scalars(stmt.order_by(CloudflareTunnel.id))).all())
    return [(route.hostname, origin_url(route)) for route in rows if route.hostname]


async def _push_ingress(
    client: CloudflareClient,
    account_id: str,
    cf_tunnel_id: str,
    routes: Iterable[tuple[str, str]],
) -> None:
    """Replace the remotely-managed ingress rules of one Cloudflare tunnel."""
    try:
        await client.put_tunnel_config(account_id, cf_tunnel_id, _ingress(routes))
    except CloudflareError as exc:
        raise ApiError("cloudflare_api_error", exc.message, 502) from exc


async def _service_for_tunnel(
    db: AsyncSession, tunnel: CloudflareTunnel
) -> CloudflareServer | None:
    if tunnel.cloudflare_server_id is not None:
        service = await db.get(CloudflareServer, tunnel.cloudflare_server_id)
        if service is not None:
            return service
    if tunnel.server_id is None:
        return None
    return await db.scalar(
        select(CloudflareServer).where(CloudflareServer.server_id == tunnel.server_id)
    )


async def _sync_primary_connector(
    db: AsyncSession,
    tunnel: CloudflareTunnel,
    status: str,
    connections: int | None,
) -> None:
    """Keep the connector row of a server tunnel in sync with Cloudflare."""
    if tunnel.server_id is None:
        return
    service = await _service_for_tunnel(db, tunnel)
    if service is None or service.id is None:
        return
    row = await db.scalar(
        select(CloudflareConnector).where(
            CloudflareConnector.cf_server_id == service.id,
            CloudflareConnector.server_id == tunnel.server_id,
        )
    )
    if row is None:
        return
    row.status = CONNECTOR_ACTIVE if connections else CONNECTOR_INSTALLING
    if connections:
        row.last_error = None
    elif status == STATUS_ACTIVE:
        row.last_error = None


async def apply_action(
    db: AsyncSession, box: SecretBox, tunnel_id: int, action: str
) -> CloudflareTunnel:
    if action not in {"pause", "resume", "stop"}:
        raise ApiError("invalid_action", "action: pause, resume или stop", 400)
    tunnel = await db.get(CloudflareTunnel, tunnel_id)
    if tunnel is None:
        raise ApiError("tunnel_not_found", "Туннель не найден", 404)
    if action == "pause" and tunnel.status not in PUBLISHED_STATUSES:
        raise ApiError("invalid_state", "Приостановить можно только активный туннель", 409)
    if action == "resume" and tunnel.status not in {STATUS_PAUSED, STATUS_STOPPED}:
        raise ApiError(
            "invalid_state",
            "Возобновить можно только приостановленный или остановленный туннель",
            409,
        )
    if action == "stop" and tunnel.status not in {*PUBLISHED_STATUSES, STATUS_PAUSED}:
        raise ApiError(
            "invalid_state",
            "Остановить можно только активный или приостановленный туннель",
            409,
        )
    service = await _service_for_tunnel(db, tunnel)
    if service is None or not service.cf_tunnel_id:
        raise ApiError("tunnel_state_invalid", "У туннеля нет сервиса cloudflared", 409)
    if service.config_src == CONFIG_SRC_LOCAL:
        return await _apply_action_local(db, box, tunnel, service, action)
    return await _apply_action_remote(db, box, tunnel, service, action)


async def _apply_action_local(
    db: AsyncSession,
    box: SecretBox,
    tunnel: CloudflareTunnel,
    service: CloudflareServer,
    action: str,
) -> CloudflareTunnel:
    """Legacy locally-managed tunnel: ingress lives in ``config.yml`` on the node."""
    if not service.token_enc:
        raise ApiError("tunnel_state_invalid", "У туннеля нет сервиса cloudflared", 409)
    server = await db.get(Server, tunnel.server_id)
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    try:
        token = box.decrypt(service.token_enc)
    except ValueError as exc:
        raise ApiError(
            "tunnel_state_invalid",
            "Не удалось расшифровать токен сервиса cloudflared",
            409,
        ) from exc

    conn = await _connect(server, box)
    try:
        if action == "pause":
            routes = await _active_routes(db, tunnel.server_id, exclude_id=tunnel.id)
            await _configure(conn, service, token, routes, start=True)
            tunnel.status = STATUS_PAUSED
        elif action == "resume":
            was_stopped = tunnel.status == STATUS_STOPPED
            state_filter = [CloudflareTunnel.status.in_(PUBLISHED_STATUSES)]
            if was_stopped:
                state_filter.append(CloudflareTunnel.status == STATUS_STOPPED)
            state_filter.append(CloudflareTunnel.id == tunnel.id)
            routes = list(
                (
                    await db.scalars(
                        select(CloudflareTunnel)
                        .where(
                            CloudflareTunnel.server_id == tunnel.server_id,
                            or_(*state_filter),
                        )
                        .order_by(CloudflareTunnel.id)
                    )
                ).all()
            )
            await _configure(conn, service, token, routes, start=True)
            if was_stopped:
                for other in routes:
                    if other.status == STATUS_STOPPED:
                        other.status = STATUS_ACTIVE
            tunnel.status = STATUS_ACTIVE
        else:
            try:
                await provisioning.stop_cloudflared(conn)
            except (ProvisionError, SSHConnectionError) as exc:
                raise ApiError("ssh_command_failed", _error_text(exc), 502) from exc
            running = (
                await db.scalars(
                    select(CloudflareTunnel).where(
                        CloudflareTunnel.server_id == tunnel.server_id,
                        CloudflareTunnel.status.in_(PUBLISHED_STATUSES),
                    )
                )
            ).all()
            for other in running:
                other.status = STATUS_STOPPED
            tunnel.status = STATUS_STOPPED
    except (ProvisionError, SSHConnectionError) as exc:
        await db.rollback()
        raise ApiError("ssh_command_failed", _error_text(exc), 502) from exc
    finally:
        await _close(conn)

    tunnel.error = None
    await db.commit()
    return tunnel


async def _account_for(
    db: AsyncSession, box: SecretBox, service: CloudflareServer
) -> tuple[CloudflareClient, str]:
    settings_row, token = await _load_context(db, box, require_valid=False)
    account_id = service.account_id or settings_row.account_id
    if not account_id:
        raise ApiError(
            "tunnel_state_invalid", "Не определён аккаунт Cloudflare для туннеля", 409
        )
    return make_client(token), account_id


async def _connector_token(
    db: AsyncSession,
    box: SecretBox,
    service: CloudflareServer,
    client: CloudflareClient,
    account_id: str,
) -> str:
    """Connector token of a remotely-managed tunnel, encrypted at rest."""
    assert service.cf_tunnel_id is not None
    if service.connector_token_enc:
        try:
            return box.decrypt(service.connector_token_enc)
        except ValueError as exc:
            raise ApiError(
                "tunnel_state_invalid",
                "Не удалось расшифровать токен коннектора туннеля",
                409,
            ) from exc
    return await _fetch_connector_token(db, box, service, client, account_id)


async def _fetch_connector_token(
    db: AsyncSession,
    box: SecretBox,
    service: CloudflareServer,
    client: CloudflareClient,
    account_id: str,
) -> str:
    assert service.cf_tunnel_id is not None
    try:
        token = await client.get_tunnel_token(account_id, service.cf_tunnel_id)
    except CloudflareError as exc:
        raise ApiError(
            "cloudflare_api_error", f"Cloudflare не отдал токен коннектора: {exc.message}", 502
        ) from exc
    service.connector_token_enc = box.encrypt(token)
    await db.flush()
    return token


async def _apply_action_remote(
    db: AsyncSession,
    box: SecretBox,
    tunnel: CloudflareTunnel,
    service: CloudflareServer,
    action: str,
) -> CloudflareTunnel:
    """Remotely-managed tunnel: ingress is changed in Cloudflare, not on the node."""
    assert service.cf_tunnel_id is not None
    client, account_id = await _account_for(db, box, service)

    if action == "stop":
        if service.server_id is not None:
            server = await db.get(Server, service.server_id)
            if server is None:
                raise ApiError("server_not_found", "Сервер не найден", 404)
            conn = await _connect(server, box)
            try:
                await provisioning.stop_cloudflared(conn)
            except (ProvisionError, SSHConnectionError) as exc:
                await db.rollback()
                raise ApiError("ssh_command_failed", _error_text(exc), 502) from exc
            finally:
                await _close(conn)
            running = (
                await db.scalars(
                    select(CloudflareTunnel).where(
                        CloudflareTunnel.server_id == service.server_id,
                        CloudflareTunnel.status.in_(PUBLISHED_STATUSES),
                    )
                )
            ).all()
            for other in running:
                other.status = STATUS_STOPPED
            tunnel.status = STATUS_STOPPED
        else:
            # External tunnel: the panel cannot stop a connector on someone
            # else's machine, so the route is withdrawn and DNS is kept.
            await _push_ingress(client, account_id, service.cf_tunnel_id, [])
            tunnel.status = STATUS_STOPPED
        tunnel.error = None
        await db.commit()
        return tunnel

    if action == "pause":
        routes = await _remote_routes(db, service, exclude_id=tunnel.id)
        await _push_ingress(client, account_id, service.cf_tunnel_id, routes)
        tunnel.status = STATUS_PAUSED
        tunnel.error = None
        await db.commit()
        return tunnel

    if tunnel.status == STATUS_STOPPED and service.server_id is not None:
        # ``stop`` silenced the whole service of the server: bring back every
        # stopped tunnel of it, as the locally-managed branch does.
        stopped = (
            await db.scalars(
                select(CloudflareTunnel).where(
                    CloudflareTunnel.server_id == service.server_id,
                    CloudflareTunnel.status == STATUS_STOPPED,
                )
            )
        ).all()
        for other in stopped:
            other.status = STATUS_ACTIVE
        await db.flush()
    routes = await _remote_routes(db, service, include_id=tunnel.id)
    await _push_ingress(client, account_id, service.cf_tunnel_id, routes)
    if service.server_id is not None:
        server = await db.get(Server, service.server_id)
        if server is not None:
            conn = await _connect(server, box)
            try:
                await provisioning.configure_cloudflared_remote(
                    conn, token=await _connector_token(db, box, service, client, account_id)
                )
            except (ProvisionError, SSHConnectionError) as exc:
                await db.rollback()
                raise ApiError("ssh_command_failed", _error_text(exc), 502) from exc
            finally:
                await _close(conn)
    status, error, connections = await _verify_tunnel(
        db, box, tunnel, connector_wait=0.0, probe_attempts=1
    )
    tunnel.status = status
    tunnel.error = error
    tunnel.connections = connections
    await _sync_primary_connector(db, tunnel, status, connections)
    await db.commit()
    return tunnel


async def _configure(
    conn: Any,
    service: CloudflareServer,
    token: str,
    routes: Iterable[CloudflareTunnel],
    *,
    start: bool,
) -> None:
    assert service.cf_tunnel_id is not None
    await provisioning.configure_cloudflared(
        conn,
        tunnel_id=service.cf_tunnel_id,
        token=token,
        routes=[(route.hostname, route.port) for route in routes],
        start=start,
    )


async def _event(
    session_factory: async_sessionmaker[AsyncSession],
    job_id: int,
    *,
    progress: int,
    step: str,
    message: str,
    level: str = "info",
) -> None:
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        if job is not None:
            job.progress = progress
            await append_event(db, job_id, step=step, message=message, level=level)
        await db.commit()


async def _unique_slug(
    db: AsyncSession,
    client: CloudflareClient,
    zone_id: str,
    zone_name: str,
    base: str,
    tunnel_id: int,
) -> str:
    for index in range(1, 51):
        slug = base if index == 1 else f"{base}-{index}"[:64]
        hostname = f"{slug}.{zone_name}"
        conflict = await db.scalar(
            select(CloudflareTunnel.id).where(
                CloudflareTunnel.hostname == hostname,
                CloudflareTunnel.id != tunnel_id,
            )
        )
        if conflict is not None:
            continue
        if await client.find_dns_record(zone_id, hostname) is None:
            return slug
    raise ProvisionError("не удалось подобрать свободный адрес в зоне Cloudflare")


async def run_tunnel_job(
    job_id: int,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        if job is None:
            return
        payload = job.payload_json or {}
        tunnel_id = payload.get("tunnel_id")
        job_type = job.type
    if tunnel_id is None:
        async with session_factory() as db:
            job = await db.get(Job, job_id)
            if job is not None:
                await finish_job(db, job, status="failed", error="Туннель не указан в задаче")
                await db.commit()
        return
    if job_type == JOB_CREATE:
        await _run_create(int(tunnel_id), job_id, box, session_factory)
    elif job_type == JOB_CONNECTOR_ADD:
        await _run_connector_add(int(tunnel_id), job_id, box, session_factory)
    elif job_type == JOB_CONNECTOR_REMOVE:
        await _run_connector_remove(int(tunnel_id), job_id, box, session_factory)
    else:
        await _run_delete(int(tunnel_id), job_id, box, session_factory)


async def _run_create(
    tunnel_id: int,
    job_id: int,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Route the create job to the locally- or remotely-managed implementation."""
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        if job is None:
            return
        tunnel = await db.get(CloudflareTunnel, tunnel_id)
        if tunnel is None:
            return
        service = await _service_for_tunnel(db, tunnel)
        config_src = service.config_src if service is not None else CONFIG_SRC_REMOTE
    if config_src == CONFIG_SRC_LOCAL:
        await _run_create_local(tunnel_id, job_id, box, session_factory)
    else:
        await _run_create_remote(tunnel_id, job_id, box, session_factory)


async def _run_create_local(
    tunnel_id: int,
    job_id: int,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Legacy locally-managed tunnel: config.yml and credentials.json on the node."""
    conn = None
    try:
        async with session_factory() as db:
            job = await db.get(Job, job_id)
            tunnel = await db.get(CloudflareTunnel, tunnel_id)
            if job is None:
                return
            if tunnel is None:
                await finish_job(db, job, status="failed", error="Туннель не найден")
                await db.commit()
                return
            server = await db.get(Server, tunnel.server_id)
            if server is None:
                raise ProvisionError("Сервер не найден")
            settings_row, token = await _load_context(db, box)
            await start_job(db, job, progress=5)
            await append_event(
                db,
                job_id,
                step="queued",
                message=f"Создание туннеля «{tunnel.name}» на сервере {server.name}",
            )
            tunnel_name = _tunnel_name(server)
            service = await db.scalar(
                select(CloudflareServer).where(CloudflareServer.server_id == server.id)
            )
            service_id = service.id if service else None
            service_tunnel_id = service.cf_tunnel_id if service else None
            service_token_enc = service.token_enc if service else None
            zone_id = settings_row.zone_id or tunnel.zone_id or ""
            zone_name = settings_row.zone_name or ""
            account_id = settings_row.account_id or ""
            base_slug = tunnel.slug
            await db.commit()

        await _event(
            session_factory, job_id, progress=10, step="ssh_connect", message="Подключение по SSH"
        )
        conn = await _connect(server, box)

        await _event(
            session_factory,
            job_id,
            progress=20,
            step="cloudflared",
            message="Проверка и установка cloudflared",
        )
        await provisioning.ensure_cloudflared(conn)

        cf = make_client(token)
        if service is None or not service_tunnel_id:
            await _event(
                session_factory,
                job_id,
                progress=30,
                step="cloudflare_tunnel",
                message="Создание туннеля в Cloudflare",
            )
            created = await cf.create_tunnel(
                account_id, tunnel_name, config_src=CONFIG_SRC_LOCAL
            )
            async with session_factory() as db:
                if service_id is not None:
                    service = await db.get(CloudflareServer, service_id)
                if service is None:
                    service = CloudflareServer(server_id=server.id)
                    db.add(service)
                service.cf_tunnel_id = str(created["id"])
                service.tunnel_name = tunnel_name
                service.token_enc = box.encrypt(str(created.get("token") or ""))
                service.account_id = account_id
                service.config_src = CONFIG_SRC_LOCAL
                await db.flush()
                row = await db.get(CloudflareTunnel, tunnel_id)
                if row is not None:
                    row.cloudflare_server_id = service.id
                await db.commit()
                service_id = service.id
                service_tunnel_id = str(created["id"])
                service_token_enc = service.token_enc
                tunnel_token = str(created.get("token") or "")
        else:
            tunnel_token = box.decrypt(service_token_enc or "")
        if service_id is None or service_tunnel_id is None:
            raise ProvisionError("у сервиса cloudflared нет идентификатора туннеля")

        await _event(
            session_factory,
            job_id,
            progress=45,
            step="dns",
            message="Создание DNS-маршрута в Cloudflare",
        )
        async with session_factory() as db:
            slug = await _unique_slug(db, cf, zone_id, zone_name, base_slug, tunnel_id)
        hostname = f"{slug}.{zone_name}"
        record = await cf.create_dns_record(zone_id, hostname, service_tunnel_id)
        async with session_factory() as db:
            row = await db.get(CloudflareTunnel, tunnel_id)
            if row is None:
                raise ProvisionError("Туннель исчез во время создания")
            row.slug = slug
            row.hostname = hostname
            row.zone_id = zone_id
            row.cf_dns_record_id = str(record["id"])
            await db.commit()

        await _event(
            session_factory,
            job_id,
            progress=70,
            step="ingress",
            message="Запись ingress-правил и запуск cloudflared",
        )
        async with session_factory() as db:
            routes = list(
                (
                    await db.scalars(
                        select(CloudflareTunnel)
                        .where(
                            CloudflareTunnel.server_id == server.id,
                            or_(
                                CloudflareTunnel.status.in_(PUBLISHED_STATUSES),
                                CloudflareTunnel.id == tunnel_id,
                            ),
                        )
                        .order_by(CloudflareTunnel.id)
                    )
                ).all()
            )
            route_pairs = [(route.hostname, route.port) for route in routes]
        await provisioning.configure_cloudflared(
            conn,
            tunnel_id=service_tunnel_id,
            token=tunnel_token,
            routes=route_pairs,
            start=True,
        )

        await _event(
            session_factory,
            job_id,
            progress=85,
            step="verify",
            message=f"Проверка коннектора и адреса https://{hostname}",
        )
        status, error = STATUS_ACTIVE, None
        try:
            async with session_factory() as db:
                row = await db.get(CloudflareTunnel, tunnel_id)
                if row is not None:
                    status, error, _connections = await _verify_tunnel(
                        db,
                        box,
                        row,
                        connector_wait=CONNECTOR_WAIT_SECONDS,
                        probe_attempts=ORIGIN_ATTEMPTS,
                    )
        except Exception as exc:  # noqa: BLE001 - the tunnel exists, verification is inconclusive
            status, error = STATUS_DEGRADED, (
                f"Не удалось проверить адрес: {_error_text(exc)}"
            )

        async with session_factory() as db:
            job = await db.get(Job, job_id)
            tunnel = await db.get(CloudflareTunnel, tunnel_id)
            if tunnel is not None:
                tunnel.status = status
                tunnel.error = error
            if job is not None and tunnel is not None:
                await finish_job(
                    db,
                    job,
                    status="succeeded",
                    result={
                        "tunnel_id": tunnel.id,
                        "hostname": tunnel.hostname,
                        "url": f"https://{tunnel.hostname}",
                        "status": status,
                        "warning": error,
                    },
                )
                if status == STATUS_ACTIVE:
                    await append_event(
                        db, job_id, step="active", message="Туннель активен и отвечает"
                    )
                else:
                    await append_event(
                        db,
                        job_id,
                        step="degraded",
                        message=f"Туннель создан, но адрес не отвечает: {error}",
                        level="warning",
                    )
            await db.commit()
        log.info(
            "cloudflare_tunnel_created",
            extra={"data": {"tunnel_id": tunnel_id, "hostname": hostname, "status": status}},
        )
    except Exception as exc:  # noqa: BLE001 - the whole job is compensated below
        message = _error_text(exc)
        log.warning(
            "cloudflare_tunnel_create_failed",
            extra={"data": {"tunnel_id": tunnel_id, "error": message[:300]}},
        )
        await _fail_create(tunnel_id, job_id, message, box, session_factory)
    finally:
        await _close(conn)


async def _run_create_remote(
    tunnel_id: int,
    job_id: int,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Remotely-managed tunnel: ingress in Cloudflare, cloudflared by token.

    A server tunnel also installs ``cloudflared`` over SSH and waits for its
    connector; an external one is published at once and stays
    ``awaiting_connector`` until the operator starts the connector on their own
    machine.
    """
    conn = None
    try:
        async with session_factory() as db:
            job = await db.get(Job, job_id)
            tunnel = await db.get(CloudflareTunnel, tunnel_id)
            if job is None:
                return
            if tunnel is None:
                await finish_job(db, job, status="failed", error="Туннель не найден")
                await db.commit()
                return
            external = tunnel.server_id is None
            server = None if external else await db.get(Server, tunnel.server_id)
            if not external and server is None:
                raise ProvisionError("Сервер не найден")
            settings_row, token = await _load_context(db, box)
            await start_job(db, job, progress=5)
            where = "внешнего туннеля" if external else f"туннеля на сервере {server.name}"
            await append_event(
                db,
                job_id,
                step="queued",
                message=f"Создание {where} «{tunnel.name}»",
            )
            tunnel_name = _external_tunnel_name(tunnel) if external else _tunnel_name(server)
            service = await _service_for_tunnel(db, tunnel)
            service_id = service.id if service else None
            cf_tunnel_id = service.cf_tunnel_id if service else None
            zone_id = settings_row.zone_id or tunnel.zone_id or ""
            zone_name = settings_row.zone_name or ""
            account_id = settings_row.account_id or ""
            base_slug = tunnel.slug
            await db.commit()

        if server is not None:
            await _event(
                session_factory,
                job_id,
                progress=10,
                step="ssh_connect",
                message="Подключение по SSH",
            )
            conn = await _connect(server, box)
            await _event(
                session_factory,
                job_id,
                progress=20,
                step="cloudflared",
                message="Проверка и установка cloudflared",
            )
            await provisioning.ensure_cloudflared(conn)

        cf = make_client(token)
        connector_token: str | None = None
        if not cf_tunnel_id:
            await _event(
                session_factory,
                job_id,
                progress=30,
                step="cloudflare_tunnel",
                message="Создание туннеля в Cloudflare (ingress в Cloudflare)",
            )
            created = await cf.create_tunnel(
                account_id, tunnel_name, config_src=CONFIG_SRC_REMOTE
            )
            cf_tunnel_id = str(created["id"])
            async with session_factory() as db:
                service_row = (
                    await db.get(CloudflareServer, service_id) if service_id else None
                )
                if service_row is None:
                    service_row = CloudflareServer(server_id=server.id if server else None)
                    db.add(service_row)
                    await db.flush()
                service_row.cf_tunnel_id = cf_tunnel_id
                service_row.tunnel_name = tunnel_name
                service_row.account_id = account_id
                service_row.config_src = CONFIG_SRC_REMOTE
                row = await db.get(CloudflareTunnel, tunnel_id)
                if row is not None:
                    row.cloudflare_server_id = service_row.id
                await db.flush()
                service_id = service_row.id
                if server is not None:
                    await _ensure_connector_row(db, service_id, server.id)
                await db.commit()
            await _event(
                session_factory,
                job_id,
                progress=35,
                step="connector_token",
                message="Получение токена коннектора",
            )
            connector_token = await cf.get_tunnel_token(account_id, cf_tunnel_id)
            async with session_factory() as db:
                service_row = (
                    await db.get(CloudflareServer, service_id) if service_id else None
                )
                if service_row is None:
                    raise ProvisionError("сервис cloudflared исчез во время создания")
                service_row.connector_token_enc = box.encrypt(connector_token)
                await db.commit()
        else:
            async with session_factory() as db:
                service_row = (
                    await db.get(CloudflareServer, service_id) if service_id else None
                )
                if service_row is None:
                    raise ProvisionError("у сервиса cloudflared нет идентификатора туннеля")
                connector_token = await _connector_token(db, box, service_row, cf, account_id)
                await db.commit()
        if service_id is None or cf_tunnel_id is None or not connector_token:
            raise ProvisionError("у сервиса cloudflared нет идентификатора или токена туннеля")

        await _event(
            session_factory,
            job_id,
            progress=45,
            step="dns",
            message="Создание DNS-маршрута в Cloudflare",
        )
        async with session_factory() as db:
            slug = await _unique_slug(db, cf, zone_id, zone_name, base_slug, tunnel_id)
        hostname = f"{slug}.{zone_name}"
        record = await cf.create_dns_record(zone_id, hostname, cf_tunnel_id)
        async with session_factory() as db:
            row = await db.get(CloudflareTunnel, tunnel_id)
            if row is None:
                raise ProvisionError("Туннель исчез во время создания")
            row.slug = slug
            row.hostname = hostname
            row.zone_id = zone_id
            row.cf_dns_record_id = str(record["id"])
            await db.commit()

        await _event(
            session_factory,
            job_id,
            progress=60,
            step="ingress",
            message="Публикация ingress-правил в Cloudflare",
        )
        async with session_factory() as db:
            service_row = await db.get(CloudflareServer, service_id)
            if service_row is None:
                raise ProvisionError("сервис cloudflared исчез во время создания")
            routes = await _remote_routes(db, service_row, include_id=tunnel_id)
        await _push_ingress(cf, account_id, cf_tunnel_id, routes)

        if server is not None:
            await _event(
                session_factory,
                job_id,
                progress=70,
                step="service",
                message="Установка cloudflared и запуск по токену коннектора",
            )
            await provisioning.configure_cloudflared_remote(conn, token=connector_token)

        await _event(
            session_factory,
            job_id,
            progress=85,
            step="verify",
            message=f"Проверка коннектора и адреса https://{hostname}",
        )
        status, error, connections = STATUS_ACTIVE, None, None
        try:
            async with session_factory() as db:
                row = await db.get(CloudflareTunnel, tunnel_id)
                if row is not None:
                    status, error, connections = await _verify_tunnel(
                        db,
                        box,
                        row,
                        connector_wait=0.0 if external else CONNECTOR_WAIT_SECONDS,
                        probe_attempts=ORIGIN_ATTEMPTS,
                    )
                    await _sync_primary_connector(db, row, status, connections)
                    await db.commit()
        except Exception as exc:  # noqa: BLE001 - the tunnel exists, verification is inconclusive
            status, error = STATUS_DEGRADED, (
                f"Не удалось проверить адрес: {_error_text(exc)}"
            )

        async with session_factory() as db:
            job = await db.get(Job, job_id)
            tunnel = await db.get(CloudflareTunnel, tunnel_id)
            if tunnel is not None:
                tunnel.status = status
                tunnel.error = error
                tunnel.connections = connections
            if job is not None and tunnel is not None:
                await finish_job(
                    db,
                    job,
                    status="succeeded",
                    result={
                        "tunnel_id": tunnel.id,
                        "hostname": tunnel.hostname,
                        "url": f"https://{tunnel.hostname}",
                        "status": status,
                        "connections": connections,
                        "warning": error,
                    },
                )
                if status == STATUS_ACTIVE:
                    await append_event(
                        db, job_id, step="active", message="Туннель активен и отвечает"
                    )
                elif status == STATUS_AWAITING_CONNECTOR:
                    await append_event(
                        db,
                        job_id,
                        step="awaiting_connector",
                        message=(
                            "Туннель создан и опубликован. Коннектор ещё не подключён: "
                            "запустите команду подключения на устройстве с приложением"
                        ),
                    )
                else:
                    await append_event(
                        db,
                        job_id,
                        step="degraded",
                        message=f"Туннель создан, но адрес не отвечает: {error}",
                        level="warning",
                    )
            await db.commit()
        log.info(
            "cloudflare_tunnel_created",
            extra={
                "data": {
                    "tunnel_id": tunnel_id,
                    "hostname": hostname,
                    "status": status,
                    "config_src": CONFIG_SRC_REMOTE,
                }
            },
        )
    except Exception as exc:  # noqa: BLE001 - the whole job is compensated below
        message = _error_text(exc)
        log.warning(
            "cloudflare_tunnel_create_failed",
            extra={"data": {"tunnel_id": tunnel_id, "error": message[:300]}},
        )
        await _fail_create(tunnel_id, job_id, message, box, session_factory)
    finally:
        await _close(conn)


async def _ensure_connector_row(
    db: AsyncSession, cf_server_id: int, server_id: int
) -> None:
    """Register the connector of the tunnel's own server; never duplicated."""
    existing = await db.scalar(
        select(CloudflareConnector).where(
            CloudflareConnector.cf_server_id == cf_server_id,
            CloudflareConnector.server_id == server_id,
        )
    )
    if existing is None:
        db.add(
            CloudflareConnector(
                cf_server_id=cf_server_id,
                server_id=server_id,
                status=CONNECTOR_INSTALLING,
            )
        )
        await db.flush()


async def _run_connector_add(
    tunnel_id: int,
    job_id: int,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Install ``cloudflared`` by token on an extra server of the same tunnel."""
    conn = None
    try:
        async with session_factory() as db:
            job = await db.get(Job, job_id)
            if job is None:
                return
            server_id = (job.payload_json or {}).get("server_id")
            tunnel = await db.get(CloudflareTunnel, tunnel_id)
            server = await db.get(Server, int(server_id)) if server_id is not None else None
            if tunnel is None or server is None:
                await finish_job(
                    db, job, status="failed", error="Туннель или сервер не найдены"
                )
                await db.commit()
                return
            service = await _service_for_tunnel(db, tunnel)
            if service is None or not service.cf_tunnel_id:
                await finish_job(
                    db, job, status="failed", error="У туннеля нет сервиса cloudflared"
                )
                await db.commit()
                return
            settings_row, token = await _load_context(db, box)
            await start_job(db, job, progress=5)
            await append_event(
                db,
                job_id,
                step="queued",
                message=f"Добавление коннектора на сервер {server.name}",
            )
            connector = await db.scalar(
                select(CloudflareConnector).where(
                    CloudflareConnector.cf_server_id == service.id,
                    CloudflareConnector.server_id == server.id,
                )
            )
            if connector is None:
                connector = CloudflareConnector(
                    cf_server_id=service.id,
                    server_id=server.id,
                    status=CONNECTOR_INSTALLING,
                )
                db.add(connector)
                await db.flush()
            connector.status = CONNECTOR_INSTALLING
            connector.last_error = None
            connector_id = connector.id
            service_id = service.id
            cf_tunnel_id = service.cf_tunnel_id
            account_id = service.account_id or settings_row.account_id or ""
            await db.commit()

        await _event(
            session_factory,
            job_id,
            progress=10,
            step="ssh_connect",
            message=f"Подключение к серверу {server.name}",
        )
        conn = await _connect(server, box)
        cf = make_client(token)
        async with session_factory() as db:
            service_row = await db.get(CloudflareServer, service_id)
            if service_row is None:
                raise ProvisionError("у туннеля нет сервиса cloudflared")
            connector_token = await _connector_token(db, box, service_row, cf, account_id)
            await db.commit()
        await _event(
            session_factory,
            job_id,
            progress=30,
            step="cloudflared",
            message="Установка cloudflared и запуск по токену коннектора",
        )
        await provisioning.configure_cloudflared_remote(conn, token=connector_token)
        await _event(
            session_factory,
            job_id,
            progress=70,
            step="verify",
            message="Ожидание соединения коннектора в Cloudflare",
        )
        connections, detail = await _wait_for_connector(
            cf, account_id, cf_tunnel_id, timeout=CONNECTOR_WAIT_SECONDS
        )
        error = None if connections else f"коннектор не появился в Cloudflare ({detail})"
        async with session_factory() as db:
            job = await db.get(Job, job_id)
            connector = await db.get(CloudflareConnector, connector_id)
            if connector is not None:
                connector.status = CONNECTOR_ACTIVE if connections else CONNECTOR_FAILED
                connector.last_error = error
            if job is not None:
                if error is None:
                    await finish_job(
                        db,
                        job,
                        status="succeeded",
                        result={
                            "tunnel_id": tunnel_id,
                            "server_id": server.id,
                            "connections": connections,
                        },
                    )
                else:
                    await finish_job(db, job, status="failed", error=error)
            await db.commit()
        log.info(
            "cloudflare_tunnel_connector_added",
            extra={
                "data": {
                    "tunnel_id": tunnel_id,
                    "server_id": server.id,
                    "connections": connections,
                }
            },
        )
    except Exception as exc:  # noqa: BLE001 - the job must always be finished
        await _fail_connector_job(job_id, session_factory, _error_text(exc))
    finally:
        await _close(conn)


async def _run_connector_remove(
    tunnel_id: int,
    job_id: int,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Stop and remove ``cloudflared`` of an extra connector server."""
    conn = None
    try:
        async with session_factory() as db:
            job = await db.get(Job, job_id)
            if job is None:
                return
            server_id = (job.payload_json or {}).get("server_id")
            tunnel = await db.get(CloudflareTunnel, tunnel_id)
            server = await db.get(Server, int(server_id)) if server_id is not None else None
            if tunnel is None or server is None:
                await finish_job(
                    db, job, status="failed", error="Туннель или сервер не найдены"
                )
                await db.commit()
                return
            service = await _service_for_tunnel(db, tunnel)
            connector = None
            if service is not None:
                connector = await db.scalar(
                    select(CloudflareConnector).where(
                        CloudflareConnector.cf_server_id == service.id,
                        CloudflareConnector.server_id == server.id,
                    )
                )
            if connector is None:
                await finish_job(
                    db,
                    job,
                    status="succeeded",
                    result={
                        "tunnel_id": tunnel_id,
                        "server_id": server.id,
                        "removed": False,
                    },
                )
                await db.commit()
                return
            await start_job(db, job, progress=5)
            await append_event(
                db,
                job_id,
                step="queued",
                message=f"Удаление коннектора на сервере {server.name}",
            )
            connector.status = CONNECTOR_REMOVING
            connector.last_error = None
            connector_id = connector.id
            await db.commit()

        conn = await _connect(server, box)
        await provisioning.remove_cloudflared(conn)
        async with session_factory() as db:
            job = await db.get(Job, job_id)
            connector = await db.get(CloudflareConnector, connector_id)
            if connector is not None:
                await db.delete(connector)
            if job is not None:
                await finish_job(
                    db,
                    job,
                    status="succeeded",
                    result={
                        "tunnel_id": tunnel_id,
                        "server_id": server.id,
                        "removed": True,
                    },
                )
            await db.commit()
        log.info(
            "cloudflare_tunnel_connector_removed",
            extra={"data": {"tunnel_id": tunnel_id, "server_id": server.id}},
        )
    except Exception as exc:  # noqa: BLE001 - the job must always be finished
        await _fail_connector_job(job_id, session_factory, _error_text(exc))
    finally:
        await _close(conn)


async def _fail_connector_job(
    job_id: int,
    session_factory: async_sessionmaker[AsyncSession],
    message: str,
) -> None:
    """Finish a failed connector job and leave the row in a readable state."""
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        server_id = (job.payload_json or {}).get("server_id") if job is not None else None
        if job is not None:
            await finish_job(db, job, status="failed", error=message[:2000])
        if server_id is not None:
            row = await db.scalar(
                select(CloudflareConnector).where(
                    CloudflareConnector.server_id == int(server_id),
                    CloudflareConnector.status.in_((CONNECTOR_INSTALLING, CONNECTOR_REMOVING)),
                )
            )
            if row is not None:
                row.status = CONNECTOR_FAILED
                row.last_error = message[:2000]
        await db.commit()
    log.warning(
        "cloudflare_tunnel_connector_failed",
        extra={"data": {"job_id": job_id, "error": message[:300]}},
    )


async def _fail_create(
    tunnel_id: int,
    job_id: int,
    message: str,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    try:
        cleaned, cleanup_error = await _cleanup_tunnel(tunnel_id, job_id, box, session_factory)
    except Exception as exc:  # noqa: BLE001 - the job must always be finished
        cleaned, cleanup_error = False, _error_text(exc)
        await _mark_cleanup_required(session_factory, tunnel_id, cleanup_error)
    error = message
    if not cleaned and cleanup_error:
        error = f"{message}; очистка не завершена: {cleanup_error}"
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        if job is not None:
            await finish_job(db, job, status="failed", error=error[:2000])
            await db.commit()


async def _run_delete(
    tunnel_id: int,
    job_id: int,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    try:
        cleaned, error = await _cleanup_tunnel(tunnel_id, job_id, box, session_factory)
    except Exception as exc:  # noqa: BLE001 - surface the error instead of a stuck job
        cleaned, error = False, _error_text(exc)
        await _mark_cleanup_required(session_factory, tunnel_id, error)
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        if job is None:
            return
        if cleaned:
            await finish_job(
                db, job, status="succeeded", result={"tunnel_id": tunnel_id, "deleted": True}
            )
        else:
            await finish_job(db, job, status="failed", error=error[:2000])
        await db.commit()


async def _mark_cleanup_required(
    session_factory: async_sessionmaker[AsyncSession], tunnel_id: int, error: str
) -> None:
    async with session_factory() as db:
        row = await db.get(CloudflareTunnel, tunnel_id)
        if row is not None:
            row.status = STATUS_CLEANUP_REQUIRED
            row.error = error[:2000]
        await db.commit()


async def _cleanup_tunnel(
    tunnel_id: int,
    job_id: int,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[bool, str]:
    """Remove DNS, ingress and (when last) the server service; idempotent.

    Remotely-managed rows (``config_src=cloudflare``) are delegated to
    :func:`_cleanup_tunnel_remote`; locally-managed ones keep the old flow.
    """
    async with session_factory() as db:
        tunnel = await db.get(CloudflareTunnel, tunnel_id)
        if tunnel is None:
            return True, ""
        service = await _service_for_tunnel(db, tunnel)
        if service is not None and service.config_src != CONFIG_SRC_LOCAL:
            await db.rollback()
            return await _cleanup_tunnel_remote(tunnel_id, job_id, box, session_factory)
        server = await db.get(Server, tunnel.server_id) if tunnel.server_id is not None else None
        if server is None:
            await db.delete(tunnel)
            await db.commit()
            return True, ""
        others = int(
            await db.scalar(
                select(func.count())
                .select_from(CloudflareTunnel)
                .where(
                    CloudflareTunnel.server_id == tunnel.server_id,
                    CloudflareTunnel.id != tunnel.id,
                )
            )
            or 0
        )
        dns_record_id = tunnel.cf_dns_record_id
        zone_id = tunnel.zone_id
        hostname = tunnel.hostname
        cf_tunnel_id = service.cf_tunnel_id if service else None
        service_token_enc = service.token_enc if service else None
        service_account_id = service.account_id if service else None
        service_id = service.id if service else None
        account_id: str | None = None
        try:
            settings_row, cf_token = await _load_context(db, box, require_valid=False)
            account_id = service_account_id or settings_row.account_id
            if not zone_id:
                zone_id = settings_row.zone_id
        except ApiError as exc:
            cf_token = None
            cf_unavailable = exc.message
        else:
            cf_unavailable = ""
        await db.commit()

    client = make_client(cf_token) if cf_token else None
    errors: list[str] = []

    if dns_record_id and zone_id:
        if client is None:
            errors.append(f"Cloudflare: {cf_unavailable}")
        else:
            try:
                await client.delete_dns_record(zone_id, dns_record_id)
            except CloudflareError as exc:
                errors.append(f"удаление DNS: {exc.message}")
            else:
                async with session_factory() as db:
                    row = await db.get(CloudflareTunnel, tunnel_id)
                    if row is not None:
                        row.cf_dns_record_id = None
                    await db.commit()
                await _event(
                    session_factory,
                    job_id,
                    progress=30,
                    step="dns_removed",
                    message="DNS-запись удалена",
                )

    conn = None
    try:
        conn = await _connect(server, box)
    except ApiError as exc:
        errors.append(f"SSH: {exc.message}")
    if conn is not None:
        try:
            if others == 0:
                await provisioning.remove_cloudflared(conn)
                await _event(
                    session_factory,
                    job_id,
                    progress=55,
                    step="service_removed",
                    message="Сервис cloudflared остановлен и снят",
                )
            elif service is not None and cf_tunnel_id and service_token_enc:
                async with session_factory() as db:
                    remaining = await _active_routes(
                        db, tunnel.server_id, exclude_id=tunnel_id
                    )
                    route_pairs = [(route.hostname, route.port) for route in remaining]
                try:
                    await provisioning.configure_cloudflared(
                        conn,
                        tunnel_id=cf_tunnel_id,
                        token=box.decrypt(service_token_enc),
                        routes=route_pairs,
                        start=False,
                    )
                    await _event(
                        session_factory,
                        job_id,
                        progress=55,
                        step="ingress_removed",
                        message="Ingress-правило удалено, сервис оставлен",
                    )
                except (ProvisionError, ValueError) as exc:
                    errors.append(f"ingress: {_error_text(exc)}")
            else:
                errors.append("у сервиса cloudflared нет идентификатора или токена")
        except (ProvisionError, SSHConnectionError) as exc:
            errors.append(f"cloudflared: {_error_text(exc)}")
        finally:
            await _close(conn)

    if others == 0 and cf_tunnel_id:
        if client is None or not account_id:
            errors.append(f"Cloudflare: {cf_unavailable or 'аккаунт не определён'}")
        else:
            try:
                await client.delete_tunnel(account_id, cf_tunnel_id)
            except CloudflareError as exc:
                errors.append(f"удаление туннеля Cloudflare: {exc.message}")
            else:
                async with session_factory() as db:
                    row = await db.get(CloudflareServer, service_id) if service_id else None
                    if row is not None:
                        row.cf_tunnel_id = None
                    await db.commit()
                await _event(
                    session_factory,
                    job_id,
                    progress=75,
                    step="cloudflare_tunnel_removed",
                    message="Туннель Cloudflare удалён",
                )

    if errors:
        error = "; ".join(errors)[:2000]
        async with session_factory() as db:
            row = await db.get(CloudflareTunnel, tunnel_id)
            if row is not None:
                row.status = STATUS_CLEANUP_REQUIRED
                row.error = error
            await db.commit()
        await _event(
            session_factory,
            job_id,
            progress=90,
            step="cleanup_required",
            message=f"Туннель требует очистки: {error[:300]}",
            level="error",
        )
        return False, error

    async with session_factory() as db:
        row = await db.get(CloudflareTunnel, tunnel_id)
        if row is not None:
            await db.delete(row)
        if others == 0 and service_id is not None:
            service_row = await db.get(CloudflareServer, service_id)
            if service_row is not None:
                await db.delete(service_row)
        await db.commit()
    await _event(
        session_factory,
        job_id,
        progress=95,
        step="deleted",
        message=f"Туннель {hostname} удалён и очищен",
    )
    log.info(
        "cloudflare_tunnel_removed",
        extra={"data": {"tunnel_id": tunnel_id, "hostname": hostname}},
    )
    return True, ""


async def _tunnel_siblings(
    db: AsyncSession, service: CloudflareServer | None, tunnel_id: int
) -> int:
    """How many other panel tunnels share this Cloudflare tunnel."""
    if service is None or service.id is None:
        return 0
    condition = (
        CloudflareTunnel.cloudflare_server_id == service.id
        if service.server_id is None
        else CloudflareTunnel.server_id == service.server_id
    )
    return int(
        await db.scalar(
            select(func.count())
            .select_from(CloudflareTunnel)
            .where(condition, CloudflareTunnel.id != tunnel_id)
        )
        or 0
    )


async def _cleanup_tunnel_remote(
    tunnel_id: int,
    job_id: int,
    box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[bool, str]:
    """Remove DNS, ingress, node unit, extra connectors and the CF tunnel."""
    async with session_factory() as db:
        tunnel = await db.get(CloudflareTunnel, tunnel_id)
        if tunnel is None:
            return True, ""
        service = await _service_for_tunnel(db, tunnel)
        server = (
            await db.get(Server, tunnel.server_id) if tunnel.server_id is not None else None
        )
        dns_record_id = tunnel.cf_dns_record_id
        zone_id = tunnel.zone_id
        hostname = tunnel.hostname
        cf_tunnel_id = service.cf_tunnel_id if service else None
        service_id = service.id if service else None
        primary_server_id = service.server_id if service else None
        others = await _tunnel_siblings(db, service, tunnel_id)
        connector_server_ids = (
            list(
                (
                    await db.scalars(
                        select(CloudflareConnector.server_id)
                        .where(CloudflareConnector.cf_server_id == service_id)
                        .order_by(CloudflareConnector.id)
                    )
                ).all()
            )
            if service_id is not None
            else []
        )
        account_id: str | None = None
        try:
            settings_row, cf_token = await _load_context(db, box, require_valid=False)
            account_id = (service.account_id if service else None) or settings_row.account_id
            if not zone_id:
                zone_id = settings_row.zone_id
        except ApiError as exc:
            cf_token = None
            cf_unavailable = exc.message
        else:
            cf_unavailable = ""
        await db.commit()

    client = make_client(cf_token) if cf_token else None
    errors: list[str] = []

    if dns_record_id and zone_id:
        if client is None:
            errors.append(f"Cloudflare: {cf_unavailable}")
        else:
            try:
                await client.delete_dns_record(zone_id, dns_record_id)
            except CloudflareError as exc:
                errors.append(f"удаление DNS: {exc.message}")
            else:
                async with session_factory() as db:
                    row = await db.get(CloudflareTunnel, tunnel_id)
                    if row is not None:
                        row.cf_dns_record_id = None
                    await db.commit()
                await _event(
                    session_factory,
                    job_id,
                    progress=30,
                    step="dns_removed",
                    message="DNS-запись удалена",
                )

    conn = None
    if server is not None:
        try:
            conn = await _connect(server, box)
        except ApiError as exc:
            errors.append(f"SSH: {exc.message}")
    if conn is not None:
        try:
            if others == 0:
                await provisioning.remove_cloudflared(conn)
                await _event(
                    session_factory,
                    job_id,
                    progress=50,
                    step="service_removed",
                    message="Сервис cloudflared остановлен и снят",
                )
            elif client is None or not account_id or not cf_tunnel_id:
                errors.append(f"Cloudflare: {cf_unavailable or 'аккаунт не определён'}")
            else:
                async with session_factory() as db:
                    service_row = (
                        await db.get(CloudflareServer, service_id) if service_id else None
                    )
                    routes = (
                        await _remote_routes(db, service_row, exclude_id=tunnel_id)
                        if service_row is not None
                        else []
                    )
                try:
                    await _push_ingress(client, account_id, cf_tunnel_id, routes)
                except ApiError as exc:
                    errors.append(f"ingress: {exc.message}")
                else:
                    await _event(
                        session_factory,
                        job_id,
                        progress=50,
                        step="ingress_removed",
                        message="Ingress-правило удалено, сервис оставлен",
                    )
        except (ProvisionError, SSHConnectionError) as exc:
            errors.append(f"cloudflared: {_error_text(exc)}")
        finally:
            await _close(conn)

    for connector_server_id in connector_server_ids:
        if connector_server_id == primary_server_id:
            continue
        async with session_factory() as db:
            extra_server = await db.get(Server, connector_server_id)
        if extra_server is None:
            continue
        try:
            extra_conn = await _connect(extra_server, box)
        except ApiError as exc:
            errors.append(f"SSH коннектора {extra_server.name}: {exc.message}")
            continue
        try:
            await provisioning.remove_cloudflared(extra_conn)
        except (ProvisionError, SSHConnectionError) as exc:
            errors.append(f"коннектор {extra_server.name}: {_error_text(exc)}")
        else:
            await _event(
                session_factory,
                job_id,
                progress=60,
                step="connector_removed",
                message=f"Коннектор на сервере {extra_server.name} снят",
            )
        finally:
            await _close(extra_conn)

    if others == 0 and cf_tunnel_id:
        if client is None or not account_id:
            errors.append(f"Cloudflare: {cf_unavailable or 'аккаунт не определён'}")
        else:
            try:
                await client.delete_tunnel_connections(account_id, cf_tunnel_id)
                await client.delete_tunnel(account_id, cf_tunnel_id)
            except CloudflareError as exc:
                errors.append(f"удаление туннеля Cloudflare: {exc.message}")
            else:
                async with session_factory() as db:
                    row = await db.get(CloudflareServer, service_id) if service_id else None
                    if row is not None:
                        row.cf_tunnel_id = None
                        row.connector_token_enc = None
                    await db.commit()
                await _event(
                    session_factory,
                    job_id,
                    progress=75,
                    step="cloudflare_tunnel_removed",
                    message="Туннель Cloudflare удалён",
                )

    if errors:
        error = "; ".join(errors)[:2000]
        async with session_factory() as db:
            row = await db.get(CloudflareTunnel, tunnel_id)
            if row is not None:
                row.status = STATUS_CLEANUP_REQUIRED
                row.error = error
            await db.commit()
        await _event(
            session_factory,
            job_id,
            progress=90,
            step="cleanup_required",
            message=f"Туннель требует очистки: {error[:300]}",
            level="error",
        )
        return False, error

    async with session_factory() as db:
        row = await db.get(CloudflareTunnel, tunnel_id)
        if row is not None:
            await db.delete(row)
        if service_id is not None and others == 0:
            rows = (
                await db.scalars(
                    select(CloudflareConnector).where(
                        CloudflareConnector.cf_server_id == service_id
                    )
                )
            ).all()
            for connector_row in rows:
                await db.delete(connector_row)
            service_row = await db.get(CloudflareServer, service_id)
            if service_row is not None:
                await db.delete(service_row)
        await db.commit()
    await _event(
        session_factory,
        job_id,
        progress=95,
        step="deleted",
        message=f"Туннель {hostname} удалён и очищен",
    )
    log.info(
        "cloudflare_tunnel_removed",
        extra={"data": {"tunnel_id": tunnel_id, "hostname": hostname}},
    )
    return True, ""


async def list_operations(
    db: AsyncSession,
    tunnel_id: int,
    *,
    limit: int = 50,
    before_id: int | None = None,
) -> list[dict[str, Any]]:
    tunnel = await db.get(CloudflareTunnel, tunnel_id)
    if tunnel is None:
        raise ApiError("tunnel_not_found", "Туннель не найден", 404)
    stmt = select(Job).where(Job.type.in_(JOB_TYPES))
    if before_id is not None:
        stmt = stmt.where(Job.id < before_id)
    jobs = list(
        (
            await db.scalars(
                stmt.order_by(Job.id.desc())
                .limit(200)
            )
        ).all()
    )
    result = []
    for job in jobs:
        if (job.payload_json or {}).get("tunnel_id") != tunnel_id:
            continue
        events = (
            await db.scalars(
                select(JobEvent).where(JobEvent.job_id == job.id).order_by(JobEvent.seq)
            )
        ).all()
        payload = job_to_dict(job)
        payload["action"] = (job.payload_json or {}).get("action")
        payload["duration_ms"] = (
            int((job.finished_at - job.started_at).total_seconds() * 1000)
            if job.started_at and job.finished_at
            else None
        )
        payload["steps"] = [
            {
                "seq": event.seq,
                "ts": event.ts.isoformat() if event.ts else None,
                "level": event.level,
                "step": event.step,
                "message": event.message,
                "data": event.data_json,
            }
            for event in events
        ]
        result.append(payload)
        if len(result) >= limit:
            break
    return result


DOCKER_IMAGE = "cloudflare/cloudflared:latest"
CLOUDFLARED_DOWNLOAD = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
)


def connector_commands(token: str, *, slug: str, origin: str) -> dict[str, str]:  # noqa: ARG001
    """Ready-to-paste commands that start a connector for this tunnel."""
    name = f"cloudflared-{slug}"
    return {
        "docker": (
            f"docker run -d --name {name} --restart unless-stopped --network host "
            f"{DOCKER_IMAGE} tunnel --no-autoupdate run --token {token}"
        ),
        "docker_compose": (
            "services:\n"
            f"  {name}:\n"
            f"    image: {DOCKER_IMAGE}\n"
            "    restart: unless-stopped\n"
            "    network_mode: host\n"
            f"    command: tunnel --no-autoupdate run --token {token}\n"
        ),
        "linux_systemd": (
            f"curl -fsSL {CLOUDFLARED_DOWNLOAD} -o /usr/local/bin/cloudflared && "
            f"chmod +x /usr/local/bin/cloudflared && cloudflared service install {token}"
        ),
        "windows": f"cloudflared.exe service install {token}",
        "macos": f"brew install cloudflared && cloudflared service install {token}",
    }


def _connector_notes(origin: str, port: int) -> list[str]:
    notes = [
        f"Приложение должно отвечать по {origin} на машине, где запускается коннектор: "
        "cloudflared передаёт запрос именно туда.",
        "Cloudflare балансирует трафик между всеми коннекторами туннеля, поэтому приложение "
        "должно быть доступно по этому адресу на каждой машине с коннектором.",
        "Токен — секрет и даёт доступ к туннелю: не публикуйте его и не храните в репозитории.",
    ]
    host = urlsplit(origin).hostname or ""
    if host in {"127.0.0.1", "localhost", "::1"}:
        notes.append(
            "Docker Desktop (Windows/macOS) не поддерживает --network host: запустите контейнер "
            f"без него и опубликуйте порт, а origin в Cloudflare задайте как "
            f"http://host.docker.internal:{port} (пересоздайте туннель с origin_url)."
        )
    return notes


async def connector_command(
    db: AsyncSession, box: SecretBox, tunnel_id: int
) -> dict[str, Any]:
    """Connector token and startup commands; the token leaves the API only here."""
    tunnel, service = await _connector_context(db, tunnel_id)
    client, account_id = await _account_for(db, box, service)
    token = await _connector_token(db, box, service, client, account_id)
    await db.commit()
    origin = origin_url(tunnel)
    return {
        "tunnel_id": tunnel.id,
        "hostname": tunnel.hostname,
        "origin_url": origin,
        "token": token,
        "commands": connector_commands(token, slug=tunnel.slug, origin=origin),
        "notes": _connector_notes(origin, tunnel.port),
    }


async def _connector_context(
    db: AsyncSession, tunnel_id: int
) -> tuple[CloudflareTunnel, CloudflareServer]:
    """Tunnel and its remotely-managed service, or a 409 explaining why not."""
    tunnel = await get_tunnel(db, tunnel_id)
    service = await _service_for_tunnel(db, tunnel)
    if service is None or not service.cf_tunnel_id:
        raise ApiError(
            "connector_not_supported",
            "У туннеля нет сервиса Cloudflare: создание не завершилось",
            409,
        )
    if service.config_src == CONFIG_SRC_LOCAL:
        raise ApiError(
            "connector_not_supported",
            "Туннель создан в локальном режиме (config.yml на узле): команда подключения "
            "недоступна. Пересоздайте туннель, чтобы он стал управляемым из Cloudflare",
            409,
        )
    return tunnel, service


async def list_connectors(db: AsyncSession, tunnel_id: int) -> dict[str, Any]:
    tunnel = await get_tunnel(db, tunnel_id)
    service = await _service_for_tunnel(db, tunnel)
    return {"tunnel_id": tunnel.id, "connectors": await connector_rows(db, service)}


async def add_connector(
    db: AsyncSession, tunnel_id: int, payload: dict[str, Any]
) -> tuple[CloudflareTunnel, Job]:
    """Queue ``tunnel_connector_add``: cloudflared by token on another server."""
    tunnel, service = await _connector_context(db, tunnel_id)
    try:
        server_id = int(payload.get("server_id"))
    except (TypeError, ValueError) as exc:
        raise ApiError("invalid_request", "Нужен server_id", 400) from exc
    if service.server_id == server_id:
        raise ApiError(
            "connector_is_primary",
            "На сервере туннеля коннектор уже работает: добавьте другой сервер",
            409,
        )
    server = await db.get(Server, server_id)
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    if server.status in {"delete_pending", "deleting", "uninstalled"}:
        raise ApiError("server_unavailable", "Сервер удаляется", 409)
    duplicate = await db.scalar(
        select(CloudflareConnector).where(
            CloudflareConnector.cf_server_id == service.id,
            CloudflareConnector.server_id == server_id,
        )
    )
    if duplicate is not None:
        raise ApiError(
            "connector_exists", "Коннектор этого туннеля на сервере уже добавлен", 409
        )
    own_service = await db.scalar(
        select(CloudflareServer).where(CloudflareServer.server_id == server_id)
    )
    if own_service is not None:
        raise ApiError(
            "connector_server_conflict",
            "На сервере уже есть свой туннель панели: cloudflared.service занят",
            409,
        )
    busy = await db.scalar(
        select(CloudflareConnector).where(CloudflareConnector.server_id == server_id)
    )
    if busy is not None:
        raise ApiError(
            "connector_server_busy",
            "Сервер уже обслуживает коннектор другого туннеля: один сервер — один коннектор",
            409,
        )
    db.add(
        CloudflareConnector(
            cf_server_id=service.id,
            server_id=server_id,
            status=CONNECTOR_INSTALLING,
        )
    )
    job = await create_job(
        db,
        JOB_CONNECTOR_ADD,
        server_id=server_id,
        payload={"tunnel_id": tunnel.id, "server_id": server_id, "action": "connector_add"},
    )
    await append_event(
        db,
        job.id,
        step="queued",
        message=f"Добавление коннектора на сервер {server.name}",
    )
    await db.commit()
    return tunnel, job


async def remove_connector(
    db: AsyncSession, tunnel_id: int, server_id: int
) -> tuple[CloudflareTunnel, Job]:
    """Queue ``tunnel_connector_remove``: stop and drop cloudflared on that server."""
    tunnel, service = await _connector_context(db, tunnel_id)
    if service.server_id == server_id:
        raise ApiError(
            "connector_is_primary",
            "Это основной коннектор туннеля: удалите туннель, чтобы снять его",
            409,
        )
    server = await db.get(Server, server_id)
    if server is None:
        raise ApiError("server_not_found", "Сервер не найден", 404)
    connector = await db.scalar(
        select(CloudflareConnector).where(
            CloudflareConnector.cf_server_id == service.id,
            CloudflareConnector.server_id == server_id,
        )
    )
    if connector is None:
        raise ApiError("connector_not_found", "Коннектор не найден", 404)
    connector.status = CONNECTOR_REMOVING
    connector.last_error = None
    job = await create_job(
        db,
        JOB_CONNECTOR_REMOVE,
        server_id=server_id,
        payload={
            "tunnel_id": tunnel.id,
            "server_id": server_id,
            "action": "connector_remove",
        },
    )
    await append_event(
        db,
        job.id,
        step="queued",
        message=f"Удаление коннектора на сервере {server.name}",
    )
    await db.commit()
    return tunnel, job
