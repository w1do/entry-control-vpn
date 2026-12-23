from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.crypto import SecretBox
from app.core.security import new_token, sha256_hex
from app.models.base import utcnow
from app.models.ops import Job
from app.models.servers import Server, ServerSecret
from app.services import ssh
from app.services.jobs import append_event, finish_job, start_job
from app.services.routing_apply import bootstrap_after_provision


def _reality_dest(value: str | None) -> str:
    """Xray REALITY expects host:port in dest/target."""
    host = (value or "www.microsoft.com").strip()
    return host if ":" in host else f"{host}:443"


AGENT_UNIT = """[Unit]
Description=VPN node agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
Environment=HOME={home}
ExecStart={base}/bin/vpn-agent serve --base {base}
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=no
ReadWritePaths={base}
PrivateTmp=yes
UMask=0077
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
"""

XRAY_UNIT = """[Unit]
Description=VPN Xray node
After=network-online.target nss-lookup.target
Wants=network-online.target

[Service]
Type=simple
Environment=XRAY_LOCATION_ASSET={base}/etc
ExecStart={base}/bin/xray run -c {base}/etc/xray.json
Restart=on-failure
RestartPreventExitStatus=23
RestartSec=2
LimitNOFILE=1000000
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=no
ReadWritePaths={base}
PrivateTmp=yes
UMask=0077

[Install]
WantedBy=multi-user.target
"""

CLOUDFLARED_BIN = "/usr/local/bin/cloudflared"
CLOUDFLARED_DIR = "/etc/cloudflared"
CLOUDFLARED_CONFIG = f"{CLOUDFLARED_DIR}/config.yml"
CLOUDFLARED_CREDENTIALS = f"{CLOUDFLARED_DIR}/credentials.json"
CLOUDFLARED_TOKEN_ENV = f"{CLOUDFLARED_DIR}/token.env"
CLOUDFLARED_UNIT_PATH = "/etc/systemd/system/cloudflared.service"
CLOUDFLARED_RELEASE = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-{arch}"
)

CLOUDFLARED_UNIT = """[Unit]
Description=Cloudflare Tunnel (managed by entry-control-vpn)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart={binary} --no-autoupdate --config {config} tunnel run
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
UMask=0077

[Install]
WantedBy=multi-user.target
"""

# Remotely-managed tunnel (``config_src=cloudflare``): ingress lives in
# Cloudflare, so the node only needs the connector token — no config.yml and no
# credentials.json. The same unit runs on the panel server and on any machine
# that joins the tunnel with the token.
CLOUDFLARED_REMOTE_UNIT = """[Unit]
Description=Cloudflare Tunnel (managed by entry-control-vpn)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile={token_env}
ExecStart={binary} tunnel --no-autoupdate run
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
UMask=0077

[Install]
WantedBy=multi-user.target
"""

# Ports and daemons that must not be published by a tunnel: they belong to the
# node itself (SSH, DNS, container runtime) or to the panel-managed node stack.
SYSTEM_PROCESSES = frozenset(
    {
        "sshd",
        "systemd",
        "systemd-resolve",
        "systemd-resolved",
        "systemd-network",
        "chronyd",
        "ntpd",
        "dockerd",
        "containerd",
        "rpcbind",
        "cupsd",
        "xray",
        "vpn-agent",
        "cloudflared",
    }
)


def cloudflared_credentials(token: str) -> dict[str, str]:
    """Convert the API tunnel token into a cloudflared credentials file."""
    padded = token + "=" * (-len(token) % 4)
    try:
        data = json.loads(base64.b64decode(padded, altchars=b"-_"))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ProvisionError("некорректный токен туннеля Cloudflare") from exc
    mapping = {"a": "AccountTag", "t": "TunnelID", "s": "TunnelSecret"}
    credentials = {out: str(data[key]) for key, out in mapping.items() if data.get(key)}
    if len(credentials) != len(mapping):
        raise ProvisionError("токен туннеля Cloudflare не содержит нужных полей")
    return credentials


def render_cloudflared_config(tunnel_id: str, routes: list[tuple[str, int]]) -> str:
    """Local ingress config shared by every route of one server tunnel."""
    lines = [
        f"tunnel: {tunnel_id}",
        f"credentials-file: {CLOUDFLARED_CREDENTIALS}",
        "no-autoupdate: true",
        "ingress:",
    ]
    for hostname, port in routes:
        lines.append(f"  - hostname: {hostname}")
        lines.append(f"    service: http://127.0.0.1:{port}")
    lines.append("  - service: http_status:404")
    return "\n".join(lines) + "\n"


def render_cloudflared_token_env(token: str) -> str:
    """systemd ``EnvironmentFile`` with the connector token."""
    return f"TUNNEL_TOKEN={token}\n"


async def _remote_text(conn: Any, path: str, *, sudo: bool = True) -> str:
    result = await ssh.run(conn, f"cat {path} 2>/dev/null || true", sudo=sudo, timeout=30)
    return result.stdout


async def _put_if_changed(
    conn: Any,
    path: str,
    content: str,
    *,
    mode: int,
    sudo: bool = True,
) -> bool:
    current = await _remote_text(conn, path, sudo=sudo)
    if current == content:
        return False
    await ssh.put_text(conn, path, content, mode=mode, sudo=sudo)
    return True


async def ensure_cloudflared(conn: Any) -> str:
    """Install the official cloudflared binary if it is missing; return its path."""
    found = await ssh.run(conn, "command -v cloudflared 2>/dev/null || true", timeout=30)
    binary = found.stdout.strip().splitlines()[0] if found.stdout.strip() else ""
    if binary:
        return binary

    uname = await ssh.run(conn, "uname -m", timeout=30)
    machine = uname.stdout.strip().lower()
    arch = "amd64" if machine in {"x86_64", "amd64"} else "arm64" if machine in {"aarch64", "arm64"} else ""
    if not arch:
        raise ProvisionError(f"неподдерживаемая архитектура сервера для cloudflared: {machine or 'unknown'}")

    url = CLOUDFLARED_RELEASE.format(arch=arch)
    download = await ssh.run(
        conn, f"curl -fsSL {url} -o /tmp/cloudflared-panel", timeout=300
    )
    if not download.ok:
        download = await ssh.run(
            conn, f"wget -qO /tmp/cloudflared-panel {url}", timeout=300
        )
    if not download.ok:
        raise ProvisionError(
            "не удалось скачать cloudflared: " + (download.stderr or download.stdout)[:400]
        )
    install = await ssh.run(
        conn,
        f"install -m 0755 /tmp/cloudflared-panel {CLOUDFLARED_BIN} && rm -f /tmp/cloudflared-panel",
        sudo=True,
        timeout=60,
    )
    if not install.ok:
        raise ProvisionError("не удалось установить cloudflared: " + install.stderr[:400])
    version = await ssh.run(conn, f"{CLOUDFLARED_BIN} --version", timeout=30)
    if not version.ok:
        raise ProvisionError("cloudflared не запускается: " + version.stderr[:400])
    return CLOUDFLARED_BIN


async def configure_cloudflared(
    conn: Any,
    *,
    tunnel_id: str,
    token: str,
    routes: list[tuple[str, int]],
    start: bool = True,
) -> bool:
    """Write the tunnel config/unit and restart the service only when it changed."""
    binary = await ensure_cloudflared(conn)
    mkdir = await ssh.run(conn, f"mkdir -p {CLOUDFLARED_DIR} && chmod 700 {CLOUDFLARED_DIR}", sudo=True)
    if not mkdir.ok:
        raise ProvisionError("не удалось создать /etc/cloudflared: " + mkdir.stderr[:400])

    config_changed = await _put_if_changed(
        conn, CLOUDFLARED_CONFIG, render_cloudflared_config(tunnel_id, routes), mode=0o600
    )
    credentials = json.dumps(cloudflared_credentials(token), indent=2) + "\n"
    credentials_changed = await _put_if_changed(
        conn, CLOUDFLARED_CREDENTIALS, credentials, mode=0o600
    )
    unit = CLOUDFLARED_UNIT.format(binary=binary, config=CLOUDFLARED_CONFIG)
    unit_changed = await _put_if_changed(conn, CLOUDFLARED_UNIT_PATH, unit, mode=0o644)
    changed = config_changed or credentials_changed or unit_changed

    await _ensure_service_running(conn, changed=changed, start=start)
    return changed


async def configure_cloudflared_remote(conn: Any, *, token: str) -> bool:
    """Run ``cloudflared`` by connector token; ingress is pushed to Cloudflare.

    Only the binary, ``/etc/cloudflared/token.env`` (0600, ``TUNNEL_TOKEN``) and
    the systemd unit are written: a remotely-managed tunnel has no
    ``config.yml`` and no ``credentials.json``.
    """
    binary = await ensure_cloudflared(conn)
    mkdir = await ssh.run(
        conn, f"mkdir -p {CLOUDFLARED_DIR} && chmod 700 {CLOUDFLARED_DIR}", sudo=True
    )
    if not mkdir.ok:
        raise ProvisionError("не удалось создать /etc/cloudflared: " + mkdir.stderr[:400])

    token_changed = await _put_if_changed(
        conn, CLOUDFLARED_TOKEN_ENV, render_cloudflared_token_env(token), mode=0o600
    )
    unit = CLOUDFLARED_REMOTE_UNIT.format(binary=binary, token_env=CLOUDFLARED_TOKEN_ENV)
    unit_changed = await _put_if_changed(conn, CLOUDFLARED_UNIT_PATH, unit, mode=0o644)
    await _ensure_service_running(conn, changed=token_changed or unit_changed, start=True)
    return token_changed or unit_changed


async def _ensure_service_running(conn: Any, *, changed: bool, start: bool) -> None:
    if changed:
        result = await ssh.run(
            conn,
            "systemctl daemon-reload && systemctl enable cloudflared.service >/dev/null 2>&1 && "
            "systemctl restart cloudflared.service",
            sudo=True,
            timeout=120,
        )
        if not result.ok:
            raise ProvisionError("не удалось перезапустить cloudflared: " + result.stderr[:400])
    elif start:
        active = await ssh.run(conn, "systemctl is-active cloudflared.service 2>/dev/null || true")
        if active.stdout.strip() != "active":
            result = await ssh.run(
                conn, "systemctl enable --now cloudflared.service", sudo=True, timeout=120
            )
            if not result.ok:
                raise ProvisionError("не удалось запустить cloudflared: " + result.stderr[:400])


async def stop_cloudflared(conn: Any) -> None:
    await ssh.run(conn, "systemctl stop cloudflared.service 2>/dev/null || true", sudo=True, timeout=120)
    active = await ssh.run(conn, "systemctl is-active cloudflared.service 2>/dev/null || true")
    if active.stdout.strip() == "active":
        raise ProvisionError("cloudflared не остановился")


async def remove_cloudflared(conn: Any) -> None:
    """Stop and remove the service, config and credentials left by the panel."""
    await ssh.run(
        conn,
        "systemctl disable --now cloudflared.service 2>/dev/null || true; "
        f"rm -f {CLOUDFLARED_UNIT_PATH} {CLOUDFLARED_CONFIG} {CLOUDFLARED_CREDENTIALS} "
        f"{CLOUDFLARED_TOKEN_ENV}; "
        f"rmdir --ignore-fail-on-non-empty {CLOUDFLARED_DIR} 2>/dev/null || true; "
        "systemctl daemon-reload",
        sudo=True,
        timeout=120,
    )
    check = await ssh.run(conn, f"test -f {CLOUDFLARED_UNIT_PATH} && echo present || echo absent")
    if "present" in check.stdout:
        raise ProvisionError("юнит cloudflared.service не удалён")


async def probe_local_http(conn: Any, port: int) -> tuple[int, str]:
    """Check that a service answers HTTP on ``127.0.0.1:<port>`` on the node.

    Returns ``(http_code, curl_error)``; ``0`` means "no HTTP answer" (curl
    missing, connection refused, timeout).
    """
    result = await ssh.run(
        conn,
        f"curl -sS -o /dev/null -m 5 -w '%{{http_code}}' http://127.0.0.1:{port}/",
        timeout=30,
    )
    code_text = (result.stdout or "").strip()
    code = int(code_text) if code_text.isdigit() else 0
    return code, (result.stderr or "").strip()[:300]


async def list_listening_ports(conn: Any) -> tuple[list[dict[str, Any]], int]:
    """Return published-able listening ports and the number of filtered system ones."""
    result = await ssh.run(conn, "ss -lntp 2>/dev/null || netstat -lntp 2>/dev/null || true")
    if not result.stdout.strip():
        raise ProvisionError("не удалось получить список слушающих портов (нет ss/netstat)")

    ports: dict[int, dict[str, Any]] = {}
    filtered = 0
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith(("State", "Active", "Proto")):
            continue
        fields = line.split()
        if len(fields) < 4:
            continue
        local = fields[3]
        if ":" not in local:
            continue
        address, _, port_text = local.rpartition(":")
        if not port_text.isdigit():
            continue
        port = int(port_text)
        if not 0 < port < 65536:
            continue
        process = ""
        match = re.search(r'users:\(\("([^"]+)"', line)
        if match:
            process = match.group(1)
        elif fields[0].startswith("tcp") and len(fields) >= 7:
            process = fields[6].split("/")[-1]
        if port < 1024 or process in SYSTEM_PROCESSES:
            filtered += 1
            continue
        ports.setdefault(
            port,
            {
                "port": port,
                "address": address.strip("[]") or "0.0.0.0",
                "process": process,
                "system": False,
            },
        )
    return sorted(ports.values(), key=lambda item: item["port"]), filtered


def bootstrap_xray_config(secret: ServerSecret, base_dir: str) -> dict[str, Any]:
    return {
        "log": {
            "loglevel": "warning",
            "access": f"{base_dir}/log/access.log",
            "error": f"{base_dir}/log/xray-error.log",
        },
        "inbounds": [
            {
                "tag": "vless-in",
                "listen": "0.0.0.0",
                "port": 443,
                "protocol": "vless",
                "settings": {"clients": [], "decryption": "none"},
                "streamSettings": {
                    "network": "tcp",
                    "security": "reality",
                    "realitySettings": {
                        "show": False,
                        "dest": _reality_dest(secret.real_dest),
                        "xver": 0,
                        "serverNames": [secret.real_sni],
                        "privateKey": "__PRIVATE_KEY__",
                        "shortIds": secret.short_ids_json or [""],
                    },
                },
                "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
            }
        ],
        "outbounds": [
            {"tag": "block", "protocol": "blackhole"},
            {"tag": "direct", "protocol": "freedom"},
        ],
        "routing": {
            "domainStrategy": "AsIs",
            "rules": [{"type": "field", "network": "tcp,udp", "outboundTag": "block"}],
        },
        "api": {
            "tag": "api",
            "listen": "127.0.0.1:10085",
            "services": ["HandlerService", "LoggerService", "StatsService"],
        },
        "stats": {},
        "policy": {
            "levels": {
                "0": {
                    "statsUserUplink": True,
                    "statsUserDownlink": True,
                    "statsUserOnline": True,
                }
            },
            "system": {
                "statsInboundUplink": True,
                "statsInboundDownlink": True,
                "statsOutboundUplink": True,
                "statsOutboundDownlink": True,
            },
        },
    }


class ProvisionError(Exception):
    pass


async def _artifacts(settings: Settings) -> tuple[Path, Path, Path, Path]:
    artifacts = Path(settings.artifacts_dir)
    xray = artifacts / "xray-linux-amd64"
    agent = artifacts / "vpn-agent-linux-amd64"
    geoip = artifacts / "geoip.dat"
    geosite = artifacts / "geosite.dat"
    missing = [str(path) for path in (xray, agent, geoip, geosite) if not path.is_file()]
    if missing:
        raise ProvisionError(
            "Артефакты узла не найдены: "
            + ", ".join(missing)
            + ". Соберите vpn-agent (make agent), положите Xray и geodata в artifacts "
            "(см. deploy/README или Makefile target artifacts)."
        )
    return xray, agent, geoip, geosite


async def run_provision_job(
    job_id: int,
    server_id: int,
    settings: Settings,
    secret_box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        server = await db.scalar(
            select(Server).options(selectinload(Server.secret)).where(Server.id == server_id)
        )
        if job is None or server is None:
            return
        secret = server.secret
        if secret is None:
            await finish_job(db, job, status="failed", error="у сервера нет секретов REALITY")
            await db.commit()
            return
        server.status = "provisioning"
        await start_job(db, job, progress=5)
        await db.commit()

    conn = None
    try:
        await _event(session_factory, job_id, progress=10, step="ssh_connect", message="Подключение по SSH")
        if server.auth_type == "key":
            private_key = secret_box.decrypt(server.secret_enc) if server.secret_enc else None
            password = None
        else:
            password = secret_box.decrypt(server.secret_enc) if server.secret_enc else None
            private_key = None
        conn = await ssh.connect(
            host=server.host,
            port=server.ssh_port,
            username=server.ssh_user,
            password=password,
            private_key=private_key,
        )

        home = await ssh.run(conn, "bash -lc 'echo $HOME'")
        base_dir = home.stdout.strip() or "/root"
        base = f"{base_dir}/config/vpn"
        home = base[: -len("/config/vpn")] if base.endswith("/config/vpn") else base_dir
        server.base_dir = base

        await _event(session_factory, job_id, progress=15, step="dirs", message=f"Создание {base}")
        mk = await ssh.run(conn, f"mkdir -p {base}/bin {base}/etc {base}/log {base}/state && chmod 700 {base}")
        if not mk.ok:
            raise ProvisionError(f"mkdir: {mk.stderr[:400]}")

        # Stop an existing installation before replacing binaries: writing over a
        # running executable fails with ETXTBSY ("Text file busy").
        await ssh.run(conn, "systemctl stop xray.service vpn-agent.service 2>/dev/null || true", sudo=True)

        xray_bin, agent_bin, geoip_dat, geosite_dat = await _artifacts(settings)

        await _event(session_factory, job_id, progress=25, step="upload_xray", message="Загрузка Xray")
        await ssh.put_file(conn, xray_bin, f"{base}/bin/xray.new", mode=0o755)
        replace = await ssh.run(conn, f"mv -f {base}/bin/xray.new {base}/bin/xray")
        if not replace.ok:
            raise ProvisionError(f"replace xray: {replace.stderr[:400]}")

        await _event(session_factory, job_id, progress=30, step="upload_geodata", message="Загрузка geosite/geoip")
        await ssh.put_file(conn, geoip_dat, f"{base}/etc/geoip.dat", mode=0o644)
        await ssh.put_file(conn, geosite_dat, f"{base}/etc/geosite.dat", mode=0o644)

        await _event(session_factory, job_id, progress=35, step="upload_agent", message="Загрузка vpn-agent")
        agent_token = new_token(32)
        await ssh.put_file(conn, agent_bin, f"{base}/bin/vpn-agent.new", mode=0o755)
        replace = await ssh.run(conn, f"mv -f {base}/bin/vpn-agent.new {base}/bin/vpn-agent")
        if not replace.ok:
            raise ProvisionError(f"replace vpn-agent: {replace.stderr[:400]}")

        agent_cfg = {
            "panel_url": settings.public_base_url,
            "token": agent_token,
            "server_id": server.id,
            "base_dir": base,
            "heartbeat_interval_s": 30,
            "config_poll_s": 10,
            "metrics_interval_s": 15,
        }
        await ssh.put_text(conn, f"{base}/etc/agent.json", json.dumps(agent_cfg, indent=2), mode=0o600)

        await _event(session_factory, job_id, progress=45, step="config", message="Запись начального конфига Xray")
        private_key_reality = (
            secret_box.decrypt(secret.reality_private_key_enc) if secret.reality_private_key_enc else ""
        )
        config = bootstrap_xray_config(secret, base)
        config["inbounds"][0]["streamSettings"]["realitySettings"]["privateKey"] = private_key_reality
        await ssh.put_text(conn, f"{base}/etc/xray.json", json.dumps(config, indent=2), mode=0o600)

        await _event(session_factory, job_id, progress=55, step="units", message="Установка systemd-юнитов")
        unit_dir = "/etc/systemd/system"
        await ssh.put_text(conn, f"{unit_dir}/xray.service", XRAY_UNIT.format(base=base), mode=0o644, sudo=True)
        await ssh.put_text(conn, f"{unit_dir}/vpn-agent.service", AGENT_UNIT.format(base=base, home=home), mode=0o644, sudo=True)

        await _event(session_factory, job_id, progress=65, step="validate", message="Проверка конфигурации Xray")
        test = await ssh.run(
            conn,
            f"XRAY_LOCATION_ASSET={base}/etc {base}/bin/xray run -test -c {base}/etc/xray.json",
            timeout=60,
        )
        if not test.ok:
            raise ProvisionError(f"xray -test failed: {test.stderr[:800]}")

        await _event(session_factory, job_id, progress=75, step="firewall", message="Настройка firewall (best-effort)")
        fw = await ssh.run(
            conn,
            "if command -v ufw >/dev/null 2>&1; then ufw allow 22/tcp >/dev/null 2>&1; "
            "ufw allow 443/tcp >/dev/null 2>&1; ufw allow 18443/tcp >/dev/null 2>&1; "
        "ufw allow 2053/tcp >/dev/null 2>&1; ufw allow 2096/tcp >/dev/null 2>&1; "
        "ufw allow 8443/tcp >/dev/null 2>&1; echo ufw; "
            "elif command -v nft >/dev/null 2>&1; then echo nft; else echo none; fi",
        )
        fw_kind = fw.stdout.strip() or "none"

        await _event(session_factory, job_id, progress=85, step="start", message="Запуск сервисов")
        start = await ssh.run(
            conn,
            "systemctl daemon-reload && systemctl enable --now xray.service vpn-agent.service && "
            "systemctl is-active xray.service vpn-agent.service",
            sudo=True,
            timeout=120,
        )
        if not start.ok:
            logs = await ssh.run(conn, "journalctl -u xray -n 40 --no-pager 2>&1 | tail -40", sudo=True)
            raise ProvisionError(f"Не удалось запустить юниты: {start.stderr[:400]}\n{logs.stdout[-1200:]}")

        async with session_factory() as db:
            server_row = await db.get(Server, server_id)
            if server_row is not None:
                server_row.agent_token_hash = sha256_hex(agent_token)
                server_row.status = "degraded"
                server_row.degraded_reason = "Агент ещё не подключился"
                server_row.base_dir = base
                server_row.updated_at = utcnow()
            job_row = await db.get(Job, job_id)
            if job_row is not None:
                await finish_job(
                    db,
                    job_row,
                    status="succeeded",
                    result={
                        "base_dir": base,
                        "firewall": fw_kind,
                        "xray_test": "ok",
                        "services": start.stdout.strip().splitlines(),
                    },
                )
            await append_event(db, job_id, step="waiting_agent", message="Ожидание первого heartbeat агента")
            await db.commit()

        async with session_factory() as db:
            server_row = await db.get(Server, server_id)
            if server_row is not None:
                try:
                    revision = await bootstrap_after_provision(db, server_row, secret_box)
                except Exception:  # noqa: BLE001 - bootstrap must not fail provisioning
                    revision = None
                if revision is not None:
                    async with session_factory() as ev_db:
                        await append_event(
                            ev_db,
                            job_id,
                            step="routing_configured",
                            message=f"Маршрутизация настроена автоматически (ревизия {revision.id})",
                        )
                        await ev_db.commit()
    except Exception as exc:  # noqa: BLE001 - report any provisioning failure to the job
        message = str(exc)
        async with session_factory() as db:
            server_row = await db.get(Server, server_id)
            if server_row is not None:
                server_row.status = "failed"
            job_row = await db.get(Job, job_id)
            if job_row is not None:
                await finish_job(db, job_row, status="failed", error=message[:2000])
            await db.commit()
    finally:
        if conn is not None:
            conn.close()
            await conn.wait_closed()


async def _event(session_factory, job_id: int, *, progress: int, step: str, message: str) -> None:
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        if job is not None:
            job.progress = progress
            await append_event(db, job_id, step=step, message=message)
        await db.commit()


async def run_uninstall_job(
    job_id: int,
    server_id: int,
    settings: Settings,
    secret_box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        server = await db.get(Server, server_id)
        if job is None or server is None:
            return
        server.status = "delete_pending"
        await start_job(db, job, progress=5)
        await db.commit()

    conn = None
    try:
        if server.auth_type == "key":
            private_key = secret_box.decrypt(server.secret_enc) if server.secret_enc else None
            password = None
        else:
            password = secret_box.decrypt(server.secret_enc) if server.secret_enc else None
            private_key = None
        await _event(session_factory, job_id, progress=15, step="ssh_connect", message="Подключение по SSH")
        conn = await ssh.connect(
            host=server.host,
            port=server.ssh_port,
            username=server.ssh_user,
            password=password,
            private_key=private_key,
        )
        await _event(session_factory, job_id, progress=35, step="uninstall", message="Остановка сервисов и удаление каталога")
        result = await ssh.run(
            conn,
            f"{server.base_dir}/bin/vpn-agent uninstall --yes 2>&1 || true",
            sudo=True,
            timeout=120,
        )
        check = await ssh.run(
            conn,
            "systemctl is-enabled xray.service vpn-agent.service 2>/dev/null; "
            'test -d "$HOME/config/vpn" && echo dir_present || echo dir_absent',
            sudo=True,
        )
        output = (result.stdout or "") + (check.stdout or "")
        if "dir_present" in output:
            raise ProvisionError("каталог ~/config/vpn всё ещё существует после uninstall: " + output[-600:])
        async with session_factory() as db:
            job_row = await db.get(Job, job_id)
            server_row = await db.get(Server, server_id)
            if job_row is not None:
                await finish_job(db, job_row, status="succeeded", result={"output": output[-2000:]})
            if server_row is not None:
                await db.delete(server_row)
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        async with session_factory() as db:
            job_row = await db.get(Job, job_id)
            server_row = await db.get(Server, server_id)
            if server_row is not None and server_row.status == "delete_pending":
                pass
            if job_row is not None:
                await finish_job(db, job_row, status="failed", error=str(exc)[:2000])
            await db.commit()
    finally:
        if conn is not None:
            conn.close()
            await conn.wait_closed()


async def execute_job(
    job_id: int,
    settings: Settings,
    secret_box: SecretBox,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        if job is None:
            return
        job_type = job.type
        server_id = job.server_id
    if job_type in {"provision", "reinstall"} and server_id is not None:
        await run_provision_job(job_id, server_id, settings, secret_box, session_factory)
        return
    if job_type == "uninstall" and server_id is not None:
        await run_uninstall_job(job_id, server_id, settings, secret_box, session_factory)
        return
    if job_type == "exit_health_check":
        from app.models.routing import Exit
        from app.services.exit_health import check_exit

        async with session_factory() as db:
            job = await db.get(Job, job_id)
            exit_id = (job.payload_json or {}).get("exit_id") if job is not None else None
            exit_row = await db.get(Exit, int(exit_id)) if exit_id is not None else None
            if job is None or exit_row is None:
                if job is not None:
                    await finish_job(db, job, status="failed", error="Выход не найден")
                await db.commit()
                return
            health, delay, detail = await check_exit(exit_row)
            exit_row.health = health
            exit_row.last_check_at = utcnow()
            exit_row.last_delay_ms = delay
            await finish_job(
                db,
                job,
                status="succeeded",
                result={"exit_id": exit_row.id, "health": health, "delay_ms": delay, "detail": detail},
            )
            await db.commit()
        return
    if job_type == "apply":
        async with session_factory() as db:
            job = await db.get(Job, job_id)
            if job is not None:
                revision_id = (job.payload_json or {}).get("revision_id")
                if revision_id is not None:
                    from app.models.routing import RoutingRevision

                    revision = await db.get(RoutingRevision, int(revision_id))
                    if revision is not None:
                        revision.status = "applied"
                        revision.applied_at = utcnow()
                await finish_job(
                    db,
                    job,
                    status="succeeded",
                    result={"revision_id": revision_id, "dispatched": True},
                )
                await append_event(
                    db,
                    job_id,
                    step="dispatched",
                    message="Конфигурация сохранена; агенты применят её при следующем опросе",
                )
            await db.commit()
        return
    if job_type in {
        "tunnel_create",
        "tunnel_delete",
        "tunnel_cleanup",
        "tunnel_connector_add",
        "tunnel_connector_remove",
    }:
        from app.services.cloudflare_tunnels import run_tunnel_job

        await run_tunnel_job(job_id, secret_box, session_factory)
        return
    async with session_factory() as db:
        job = await db.get(Job, job_id)
        if job is not None:
            await finish_job(db, job, status="failed", error=f"job type {job_type} ещё не реализован")
            await db.commit()
