from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from alembic.config import Config

from alembic import command

BACKEND = Path(__file__).resolve().parents[1]
LEGACY_REVISION = "f4b8c1d6e2a9"


def _alembic_config() -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    return config


def _insert_legacy_rows(db_path: Path) -> None:
    """Rows exactly as the first release wrote them: no config_src column yet."""
    now = datetime.utcnow().isoformat(sep=" ")
    con = sqlite3.connect(db_path)
    con.execute(
        "INSERT INTO servers (id, name, host, ssh_port, ssh_user, auth_type, roles, status, "
        "base_dir, created_at, updated_at) VALUES (1, 'node-1', '203.0.113.10', 22, 'root', "
        "'password', 'entry', 'online', '/root/config/vpn', ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO cloudflare_servers (id, server_id, cf_tunnel_id, tunnel_name, account_id, "
        "token_enc, created_at, updated_at) VALUES (1, 1, 'tunnel-1', 'panel-node-1', 'acc', "
        "'enc-token', ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO cloudflare_tunnels (id, server_id, cloudflare_server_id, name, slug, "
        "hostname, port, status, zone_id, cf_dns_record_id, error, created_at, updated_at) "
        "VALUES (1, 1, 1, 'Ассистент', 'assistent', 'assistent.example.com', 8000, 'active', "
        "'zone-1', 'dns-1', NULL, ?, ?)",
        (now, now),
    )
    con.commit()
    con.close()


def test_upgrade_keeps_locally_managed_rows_and_allows_external_tunnels(
    tmp_path, monkeypatch
) -> None:
    db_path = tmp_path / "migrated.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    config = _alembic_config()

    command.upgrade(config, LEGACY_REVISION)
    _insert_legacy_rows(db_path)
    command.upgrade(config, "head")

    con = sqlite3.connect(db_path)
    try:
        servers = con.execute(
            "SELECT id, server_id, config_src, connector_token_enc FROM cloudflare_servers"
        ).fetchall()
        tunnels = con.execute(
            "SELECT id, server_id, hostname, status, origin_url, connections "
            "FROM cloudflare_tunnels"
        ).fetchall()
        connectors = con.execute(
            "SELECT cf_server_id, server_id, status, last_error FROM cloudflare_connectors"
        ).fetchall()
        servers_columns = {row[1]: row[3] for row in con.execute("PRAGMA table_info(cloudflare_servers)")}
        tunnels_columns = {row[1]: row[3] for row in con.execute("PRAGMA table_info(cloudflare_tunnels)")}
        indexes = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name LIKE "
                "'cloudflare%'"
            )
        }
    finally:
        con.close()

    # legacy rows survive and still mean "locally managed"
    assert servers == [(1, 1, "local", None)]
    assert tunnels == [(1, 1, "assistent.example.com", "active", None, None)]
    assert connectors == []
    # server_id is nullable for external tunnels, the unique indexes are intact
    assert servers_columns["server_id"] == 0
    assert tunnels_columns["server_id"] == 0
    assert {"origin_url", "connections"} <= set(tunnels_columns)
    assert "ix_cloudflare_servers_server_id" in indexes
    assert {
        "ix_cloudflare_connectors_cf_server_id",
        "ix_cloudflare_connectors_server_id",
    } <= indexes

    # an external tunnel (no panel server) can be stored now
    now = datetime.utcnow().isoformat(sep=" ")
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO cloudflare_servers (id, server_id, cf_tunnel_id, tunnel_name, "
            "account_id, config_src, created_at, updated_at) VALUES (2, NULL, 'tunnel-2', "
            "'panel-ext-laptop', 'acc', 'cloudflare', ?, ?)",
            (now, now),
        )
        con.execute(
            "INSERT INTO cloudflare_tunnels (id, server_id, cloudflare_server_id, name, slug, "
            "hostname, port, status, origin_url, created_at, updated_at) VALUES (2, NULL, 2, "
            "'Ноутбук', 'noutbuk', 'noutbuk.example.com', 8088, 'awaiting_connector', "
            "'http://127.0.0.1:8088', ?, ?)",
            (now, now),
        )
        con.execute(
            "INSERT INTO cloudflare_connectors (cf_server_id, server_id, status, created_at, "
            "updated_at) VALUES (2, 1, 'active', ?, ?)",
            (now, now),
        )
        con.commit()
        assert con.execute(
            "SELECT server_id FROM cloudflare_tunnels WHERE id = 2"
        ).fetchone() == (None,)
        assert con.execute(
            "SELECT cf_server_id, server_id, status FROM cloudflare_connectors"
        ).fetchall() == [(2, 1, "active")]
    finally:
        con.close()
