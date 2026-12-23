"""Minimal Cloudflare API client for panel-managed tunnels.

Only the endpoints needed by the panel are wrapped: token verification, zone
discovery, tunnel lifecycle, remotely-managed ingress and DNS CNAME records. The
API token and the tunnel connector token are kept in memory for the request only
and are never put into messages, logs or exceptions.
"""

from __future__ import annotations

from typing import Any

import httpx

DEFAULT_BASE_URL = "https://api.cloudflare.com/client/v4"
TIMEOUT_SECONDS = 20.0

CONFIG_SRC_REMOTE = "cloudflare"
CONFIG_SRC_LOCAL = "local"


class CloudflareError(Exception):
    """Cloudflare API call failed; ``message`` is safe to show to the operator."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class CloudflareClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._transport = transport

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        allow_not_found: bool = False,
    ) -> Any:
        headers = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                transport=self._transport,
                headers=headers,
            ) as client:
                response = await client.request(method, path, json=json, params=params)
        except httpx.HTTPError as exc:
            raise CloudflareError(f"Cloudflare API недоступен: {exc}") from exc

        if allow_not_found and response.status_code == 404:
            return None
        try:
            payload = response.json()
        except ValueError as exc:
            raise CloudflareError(
                f"Cloudflare API вернул не-JSON ответ (HTTP {response.status_code})"
            ) from exc
        if response.status_code >= 400 or not payload.get("success"):
            raise CloudflareError(
                self._error_message(payload, response.status_code),
                status_code=response.status_code,
            )
        return payload.get("result")

    @staticmethod
    def _error_message(payload: dict[str, Any], status_code: int) -> str:
        errors = payload.get("errors") or []
        parts = []
        for error in errors:
            if not isinstance(error, dict):
                continue
            code = error.get("code")
            message = str(error.get("message") or "").strip()
            parts.append(f"{code}: {message}" if code is not None else message)
        text = "; ".join(part for part in parts if part)
        return text or f"Cloudflare API вернул HTTP {status_code}"

    async def verify_token(self) -> None:
        result = await self._request("GET", "/user/tokens/verify")
        if not isinstance(result, dict) or result.get("status") != "active":
            raise CloudflareError("API-токен Cloudflare неактивен")

    async def list_zones(self) -> list[dict[str, Any]]:
        result = await self._request("GET", "/zones", params={"per_page": 50, "status": "active"})
        return [zone for zone in result or [] if isinstance(zone, dict) and zone.get("id")]

    async def get_zone(self, zone_id: str) -> dict[str, Any]:
        result = await self._request("GET", f"/zones/{zone_id}")
        if not isinstance(result, dict):
            raise CloudflareError("Зона Cloudflare не найдена")
        return result

    async def create_tunnel(
        self, account_id: str, name: str, *, config_src: str = CONFIG_SRC_REMOTE
    ) -> dict[str, Any]:
        """Create a tunnel; ``config_src=cloudflare`` keeps ingress in Cloudflare."""
        result = await self._request(
            "POST",
            f"/accounts/{account_id}/cfd_tunnel",
            json={"name": name, "config_src": config_src},
        )
        if not isinstance(result, dict) or not result.get("id"):
            raise CloudflareError("Cloudflare не вернул идентификатор туннеля")
        return result

    async def get_tunnel_token(self, account_id: str, tunnel_id: str) -> str:
        """Read the connector token: the only secret a ``cloudflared`` needs.

        The token is returned to the caller as-is and never lands in an error
        message: a failed call raises :class:`CloudflareError` without it.
        """
        result = await self._request(
            "GET", f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/token"
        )
        token = result if isinstance(result, str) else None
        if token is None and isinstance(result, dict):
            token = result.get("token")
        if not token or not isinstance(token, str):
            raise CloudflareError("Cloudflare не вернул токен коннектора туннеля")
        return token

    async def get_tunnel_config(
        self, account_id: str, tunnel_id: str
    ) -> list[dict[str, Any]]:
        """Read the remotely-managed ingress rules of a tunnel."""
        result = await self._request(
            "GET", f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/configurations"
        )
        config = result.get("config") if isinstance(result, dict) else None
        ingress = config.get("ingress") if isinstance(config, dict) else None
        return [rule for rule in ingress or [] if isinstance(rule, dict)]

    async def put_tunnel_config(
        self, account_id: str, tunnel_id: str, ingress: list[dict[str, Any]]
    ) -> None:
        """Replace the remotely-managed ingress rules of a tunnel."""
        await self._request(
            "PUT",
            f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/configurations",
            json={"config": {"ingress": ingress}},
        )

    async def delete_tunnel_connections(self, account_id: str, tunnel_id: str) -> None:
        """Drop live connectors before the tunnel itself is deleted."""
        await self._request(
            "DELETE",
            f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}/connections",
            allow_not_found=True,
        )

    async def get_tunnel(self, account_id: str, tunnel_id: str) -> dict[str, Any]:
        """Read a tunnel: ``status`` and live ``connections`` of the connectors."""
        result = await self._request("GET", f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}")
        if not isinstance(result, dict):
            raise CloudflareError("Cloudflare не вернул данные туннеля")
        return result

    async def delete_tunnel(self, account_id: str, tunnel_id: str) -> None:
        await self._request(
            "DELETE",
            f"/accounts/{account_id}/cfd_tunnel/{tunnel_id}",
            params={"cascade": "true"},
            allow_not_found=True,
        )

    async def find_dns_record(self, zone_id: str, hostname: str) -> dict[str, Any] | None:
        result = await self._request(
            "GET", f"/zones/{zone_id}/dns_records", params={"name": hostname, "per_page": 1}
        )
        for record in result or []:
            if isinstance(record, dict) and record.get("name") == hostname:
                return record
        return None

    async def create_dns_record(
        self, zone_id: str, hostname: str, tunnel_id: str
    ) -> dict[str, Any]:
        result = await self._request(
            "POST",
            f"/zones/{zone_id}/dns_records",
            json={
                "type": "CNAME",
                "name": hostname,
                "content": f"{tunnel_id}.cfargotunnel.com",
                "proxied": True,
                "ttl": 1,
                "comment": "Managed by entry-control-vpn panel",
            },
        )
        if not isinstance(result, dict) or not result.get("id"):
            raise CloudflareError("Cloudflare не вернул идентификатор DNS-записи")
        return result

    async def delete_dns_record(self, zone_id: str, record_id: str) -> None:
        await self._request(
            "DELETE",
            f"/zones/{zone_id}/dns_records/{record_id}",
            allow_not_found=True,
        )
