from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UTCDateTime, utcnow


class CloudflareSettings(Base):
    """Singleton panel settings for the Cloudflare integration (id=1).

    The API token is encrypted with Fernet and only its last four characters are
    exposed to the UI; the ciphertext never leaves the service layer.
    """

    __tablename__ = "cloudflare_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    api_token_enc: Mapped[str | None] = mapped_column(Text, default=None)
    api_token_last4: Mapped[str | None] = mapped_column(String(4), default=None)
    zone_id: Mapped[str | None] = mapped_column(String(64), default=None)
    zone_name: Mapped[str | None] = mapped_column(String(255), default=None)
    account_id: Mapped[str | None] = mapped_column(String(64), default=None)
    token_valid: Mapped[bool | None] = mapped_column(Boolean, default=None)
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=None)
    last_error: Mapped[str | None] = mapped_column(Text, default=None)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class CloudflareServer(Base):
    """Cloudflare tunnel and cloudflared service shared by all routes of a server.

    ``config_src='cloudflare'`` is a remotely-managed tunnel: ingress lives in
    Cloudflare and any machine joins it with the connector token. Rows migrated
    from the first release keep ``config_src='local'`` (credentials.json and
    config.yml on the node). ``server_id`` is NULL for an external tunnel, which
    is published from a computer or a machine that the panel does not manage.
    """

    __tablename__ = "cloudflare_servers"
    __table_args__ = (Index("ix_cloudflare_servers_server_id", "server_id", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    server_id: Mapped[int | None] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), default=None
    )
    cf_tunnel_id: Mapped[str | None] = mapped_column(String(64), unique=True, default=None)
    tunnel_name: Mapped[str] = mapped_column(String(128), default="")
    account_id: Mapped[str | None] = mapped_column(String(64), default=None)
    token_enc: Mapped[str | None] = mapped_column(Text, default=None)
    config_src: Mapped[str] = mapped_column(String(16), default="local", server_default="local")
    connector_token_enc: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class CloudflareConnector(Base):
    """Extra connector of one Cloudflare tunnel running on a panel server.

    Cloudflare balances traffic between every connected ``cloudflared``, so an
    extra connector is only useful when the published origin is reachable from
    that server too.
    """

    __tablename__ = "cloudflare_connectors"
    __table_args__ = (
        UniqueConstraint(
            "cf_server_id", "server_id", name="uq_cloudflare_connectors_cf_server_id_server_id"
        ),
        Index("ix_cloudflare_connectors_cf_server_id", "cf_server_id"),
        Index("ix_cloudflare_connectors_server_id", "server_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    cf_server_id: Mapped[int] = mapped_column(
        ForeignKey("cloudflare_servers.id", ondelete="CASCADE")
    )
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), default="installing")
    last_error: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class CloudflareTunnel(Base):
    """A published route: one hostname on a server tunnel pointing at a local port."""

    __tablename__ = "cloudflare_tunnels"
    __table_args__ = (
        UniqueConstraint("server_id", "slug", name="uq_cloudflare_tunnels_server_id_slug"),
        Index("ix_cloudflare_tunnels_status", "status"),
        Index("ix_cloudflare_tunnels_server_id", "server_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    server_id: Mapped[int | None] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), default=None
    )
    cloudflare_server_id: Mapped[int | None] = mapped_column(
        ForeignKey("cloudflare_servers.id", ondelete="CASCADE"), default=None
    )
    name: Mapped[str] = mapped_column(String(128))
    slug: Mapped[str] = mapped_column(String(64))
    hostname: Mapped[str] = mapped_column(String(255), unique=True)
    port: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="creating")
    origin_url: Mapped[str | None] = mapped_column(String(512), default=None)
    connections: Mapped[int | None] = mapped_column(Integer, default=None)
    zone_id: Mapped[str | None] = mapped_column(String(64), default=None)
    cf_dns_record_id: Mapped[str | None] = mapped_column(String(64), default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
