"""Entry inbound port health and transport-variant selection.

The panel probes every transport port of the entry nodes over plain TCP from its
own vantage point.  An unreachable port means "links built on this port will not
connect from the panel's network" - typically RU DPI blocking one IP:port pair
while the node itself stays healthy (SSH and the other ports keep answering).

`pick_variant` is the single place that decides which transport a client link,
QR or subscription uses: the server's preferred variant while its port is
reachable (or never probed), otherwise the first reachable fallback.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.compiler.transports import (
    FALLBACK_ORDER,
    VARIANTS,
    TransportVariant,
    variant_by_id,
    variant_or_main,
)
from app.core.timeutils import ensure_utc, utcnow
from app.models.servers import Server

PROBE_TIMEOUT = 6.0
# Health older than this is ignored: an unreachable port must be re-confirmed by
# a fresh probe before the panel silently switches everybody to another variant.
HEALTH_STALE_SECONDS = 900


async def _probe_port(host: str, port: int, timeout: float) -> tuple[bool, int | None, str]:
    started = time.monotonic()
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (TimeoutError, OSError) as exc:
        return False, None, f"connect failed: {exc}"
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return True, int((time.monotonic() - started) * 1000), "tcp connect ok"


async def probe_server(server: Server, *, timeout: float = PROBE_TIMEOUT) -> dict[str, dict]:
    """Probe every transport port of one entry node; returns the stored JSON shape."""
    checked_at = utcnow().isoformat()
    result: dict[str, dict] = {}
    for variant in VARIANTS:
        ok, delay, detail = await _probe_port(server.host, variant.port, timeout)
        result[variant.id] = {
            "port": variant.port,
            "ok": ok,
            "delay_ms": delay,
            "checked_at": checked_at,
            "detail": detail,
        }
    return result


def health_map(
    server: Server,
    *,
    now: datetime | None = None,
    max_age: int = HEALTH_STALE_SECONDS,
) -> dict[str, dict]:
    """Return fresh per-variant probe results; stale entries are dropped."""
    raw = server.entry_health_json or {}
    moment = ensure_utc(now) or utcnow()
    fresh: dict[str, dict] = {}
    for variant_id, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        try:
            checked = ensure_utc(datetime.fromisoformat(str(entry.get("checked_at"))))
        except (TypeError, ValueError):
            checked = None
        if checked is None or (moment - checked).total_seconds() > max_age:
            continue
        fresh[str(variant_id)] = entry
    return fresh


def _ordered_variants(preferred: TransportVariant, tcp_only: bool) -> list[TransportVariant]:
    order: list[str] = [preferred.id, *FALLBACK_ORDER, *(v.id for v in VARIANTS)]
    seen: set[str] = set()
    result: list[TransportVariant] = []
    for variant_id in order:
        if variant_id in seen:
            continue
        seen.add(variant_id)
        variant = variant_by_id(variant_id)
        if variant is None or (tcp_only and variant.network != "tcp"):
            continue
        result.append(variant)
    return result


def pick_variant(
    server: Server,
    *,
    tcp_only: bool = False,
    health: dict[str, dict] | None = None,
) -> TransportVariant:
    """Choose the transport to hand out: preferred while healthy, else a healthy fallback.

    `tcp_only` is used for smart profiles (sing-box/Clash) that only speak the
    TCP family with XTLS Vision.
    """
    measured = health if health is not None else health_map(server)
    preferred = variant_or_main(
        getattr(server, "preferred_variant", None) or "tcp-vision"
    )
    ordered = _ordered_variants(preferred, tcp_only)
    if not ordered:
        return preferred
    for variant in ordered:
        if measured.get(variant.id, {}).get("ok") is not False:
            return variant
    return ordered[0]


def blocked_variants(
    server: Server, *, health: dict[str, dict] | None = None
) -> list[TransportVariant]:
    """Variants proven unreachable while at least one other port answers."""
    measured = health if health is not None else health_map(server)
    dead = [v for v in VARIANTS if measured.get(v.id, {}).get("ok") is False]
    alive = [v for v in VARIANTS if measured.get(v.id, {}).get("ok") is True]
    return dead if dead and alive else []


async def refresh_entry_health(session: AsyncSession) -> dict[str, int]:
    """Probe every entry node and persist the results in servers.entry_health_json."""
    servers = list(
        (
            await session.scalars(
                select(Server).where(Server.roles.in_(["entry", "both"])).order_by(Server.id)
            )
        ).all()
    )
    blocked = 0
    for server in servers:
        server.entry_health_json = await probe_server(server)
        if blocked_variants(server, health=server.entry_health_json):
            blocked += 1
    await session.flush()
    return {"servers": len(servers), "blocked": blocked}
