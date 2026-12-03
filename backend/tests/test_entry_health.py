"""Entry transport selection: preferred variant, blocked-port fallback, links."""

from __future__ import annotations

from datetime import timedelta

from app.compiler.transports import VARIANTS
from app.core.timeutils import utcnow
from app.models.routing import Client
from app.models.servers import Server, ServerSecret
from app.services.entry_health import blocked_variants, health_map, pick_variant
from app.services.links import build_connection_variants, build_entry_endpoint


def _health(*, dead: tuple[str, ...] = (), checked_at: str | None = None) -> dict[str, dict]:
    stamp = checked_at or utcnow().isoformat()
    return {
        variant.id: {
            "port": variant.port,
            "ok": variant.id not in dead,
            "delay_ms": 40,
            "checked_at": stamp,
        }
        for variant in VARIANTS
    }


def _server(preferred: str = "tcp-vision", health: dict[str, dict] | None = None) -> Server:
    return Server(
        id=1,
        name="vlad-nl",
        host="203.0.113.5",
        roles="entry",
        preferred_variant=preferred,
        entry_health_json=health,
    )


def _secret() -> ServerSecret:
    return ServerSecret(
        server_id=1,
        reality_public_key="PUBKEY",
        short_ids_json=["abcd1234"],
        real_dest="example.com",
        real_sni="example.com",
    )


def _client() -> Client:
    return Client(
        id=1,
        name="vlad",
        uuid="11111111-2222-3333-4444-555555555555",
        email_tag="client-1@vpn",
        sub_token="token",
    )


def test_preferred_variant_wins_while_healthy() -> None:
    server = _server(health=_health())
    assert pick_variant(server).id == "tcp-vision"


def test_blocked_443_falls_back_to_xhttp_and_tcp_for_smart_profiles() -> None:
    server = _server(health=_health(dead=("tcp-vision",)))
    assert pick_variant(server).id == "xhttp"
    assert pick_variant(server, tcp_only=True).id == "tcp"
    assert [variant.id for variant in blocked_variants(server)] == ["tcp-vision"]


def test_stale_probe_results_are_ignored() -> None:
    stale = (utcnow() - timedelta(hours=2)).isoformat()
    server = _server(health=_health(dead=("tcp-vision",), checked_at=stale))
    assert health_map(server) == {}
    assert pick_variant(server).id == "tcp-vision"
    assert blocked_variants(server) == []


def test_link_uses_the_selected_variant_port() -> None:
    server = _server(health=_health(dead=("tcp-vision",)))
    endpoint = build_entry_endpoint(server, _secret(), _client())
    assert endpoint.port == 2053
    assert endpoint.flow == ""

    tcp_endpoint = build_entry_endpoint(
        server, _secret(), _client(), variant=pick_variant(server, tcp_only=True)
    )
    assert tcp_endpoint.port == 2096
    assert tcp_endpoint.flow == ""


def test_variants_report_health_and_recommendation() -> None:
    server = _server(health=_health(dead=("tcp-vision",)))
    variants = {item["id"]: item for item in build_connection_variants(server, _secret(), _client())}
    assert variants["tcp-vision"]["healthy"] is False
    assert variants["tcp-vision"]["recommended"] is False
    assert variants["xhttp"]["recommended"] is True
    assert variants["tcp-vision"]["preferred"] is True
