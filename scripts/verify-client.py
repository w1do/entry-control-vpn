#!/usr/bin/env python3
"""End-to-end check of one client: panel link -> local Xray -> exit IP + speed.

Builds a real client configuration from the panel API (the same VLESS link the
user gets), starts the bundled Xray binary with a local SOCKS inbound, and
reports the exit IP and optional throughput. This is the only check that proves
the whole chain (client -> entry -> exit) actually works; server status and
revision numbers alone do not.

Usage:
    python3 scripts/verify-client.py --client 2
    python3 scripts/verify-client.py --client Den --speed
    PANEL_PASSWORD=... python3 scripts/verify-client.py --client 2 \
        --base http://127.0.0.1:8010 --xray artifacts/xray-linux-amd64

Flags:
    --client    client id or exact name (required)
    --base      panel base URL (default http://127.0.0.1:8010)
    --email     admin email (default $PANEL_EMAIL or admin@vpn.local)
    --password  admin password (default $PANEL_PASSWORD)
    --xray      Xray binary (default $XRAY_BIN or artifacts/xray-linux-amd64)
    --variant   transport to test (default tcp-vision)
    --speed     also download 10 MB and report throughput
    --timeout   per-request timeout in seconds (default 25)

Exit code: 0 on success, 1 on any failure. Requires curl (HTTP over SOCKS).
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import NoReturn

DEFAULT_BASE = "http://127.0.0.1:8010"
DEFAULT_EMAIL = "admin@vpn.local"
IP_URL = "https://ipv4.icanhazip.com"
SPEED_URL = "https://speed.cloudflare.com/__down?bytes=5000000"
SPEED_BYTES = 5_000_000


def die(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


class Panel:
    """Minimal panel client: cookie session + JSON GETs (no CSRF needed)."""

    def __init__(self, base: str, timeout: float) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )

    def _request(self, method: str, path: str, payload: dict | None = None):
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base + path, data=data, headers=headers, method=method
        )
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            die(f"{method} {path} -> HTTP {exc.code}: {body[:300]}")
        except urllib.error.URLError as exc:
            die(f"{method} {path} -> {exc.reason} (панель запущена?)")

    def login(self, email: str, password: str) -> None:
        status, _ = self._request(
            "POST", "/api/v1/auth/login", {"email": email, "password": password}
        )
        if status != 200:
            die(f"login failed (HTTP {status})")

    def get(self, path: str):
        return self._request("GET", path)[1]


def find_client(panel: Panel, wanted: str) -> dict:
    clients = panel.get("/api/v1/clients") or []
    for client in clients:
        if str(client.get("id")) == wanted or client.get("name") == wanted:
            return client
    names = ", ".join(f"{c.get('id')}={c.get('name')}" for c in clients)
    die(f"клиент {wanted!r} не найден. Есть: {names}")


def build_xray_config(link: str, socks_port: int) -> dict:
    parsed = urllib.parse.urlparse(link)
    query = dict(urllib.parse.parse_qsl(parsed.query))
    if parsed.scheme != "vless":
        die(f"ожидалась vless-ссылка, получено {parsed.scheme!r}")
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [
            {
                "tag": "socks",
                "listen": "127.0.0.1",
                "port": socks_port,
                "protocol": "socks",
                "settings": {"udp": False},
            }
        ],
        "outbounds": [
            {
                "protocol": "vless",
                "settings": {
                    "vnext": [
                        {
                            "address": parsed.hostname,
                            "port": parsed.port,
                            "users": [
                                {
                                    "id": parsed.username,
                                    "encryption": "none",
                                    "flow": query.get("flow", ""),
                                }
                            ],
                        }
                    ]
                },
                "streamSettings": {
                    "network": "tcp",
                    "security": "reality",
                    "realitySettings": {
                        "serverName": query.get("sni"),
                        "fingerprint": query.get("fp", "chrome"),
                        "publicKey": query.get("pbk"),
                        "shortId": query.get("sid"),
                        "spiderX": query.get("spx", "/"),
                    },
                },
            }
        ],
    }


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_port(port: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket() as sock:
            sock.settimeout(0.5)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.2)
    return False


def curl(url: str, port: int, extra: list[str], timeout: float) -> str:
    command = [
        "curl", "-4", "-s", "--socks5-hostname", f"127.0.0.1:{port}",
        "-m", str(int(timeout)), *extra, url,
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    return result.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--client", required=True, help="id или точное имя клиента")
    parser.add_argument("--base", default=os.environ.get("PANEL_BASE", DEFAULT_BASE))
    parser.add_argument("--email", default=os.environ.get("PANEL_EMAIL", DEFAULT_EMAIL))
    parser.add_argument("--password", default=os.environ.get("PANEL_PASSWORD", ""))
    parser.add_argument(
        "--xray", default=os.environ.get("XRAY_BIN", "artifacts/xray-linux-amd64")
    )
    parser.add_argument("--variant", default="tcp-vision")
    parser.add_argument("--speed", action="store_true")
    parser.add_argument("--timeout", type=float, default=25.0)
    args = parser.parse_args()

    if not args.password:
        die("нужен пароль админа: --password или PANEL_PASSWORD")
    xray = pathlib.Path(args.xray)
    if not xray.is_file():
        die(f"Xray не найден: {xray} (соберите артефакты: make artifacts)")

    panel = Panel(args.base, args.timeout)
    panel.login(args.email, args.password)
    client = find_client(panel, args.client)
    connection = panel.get(f"/api/v1/clients/{client['id']}/connection")
    variants = {variant["id"]: variant for variant in connection.get("variants", [])}
    if args.variant not in variants:
        die(f"вариант {args.variant!r} недоступен: {sorted(variants)}")
    link = variants[args.variant]["url"]

    port = free_port()
    config = build_xray_config(link, port)
    parsed = urllib.parse.urlparse(link)
    print(f"client   : {client['id']} ({client['name']})")
    print(f"group    : {(connection.get('group') or {}).get('name', '-')}")
    print(f"variant  : {args.variant} -> {parsed.hostname}:{parsed.port}")

    with tempfile.TemporaryDirectory(prefix="verify-client-") as tmp:
        config_path = pathlib.Path(tmp) / "xray.json"
        config_path.write_text(json.dumps(config, indent=2))
        log_path = pathlib.Path(tmp) / "xray.log"
        with log_path.open("w") as log:
            process = subprocess.Popen(
                [str(xray), "run", "-c", str(config_path)],
                stdout=log, stderr=log,
            )
        try:
            if not wait_port(port):
                log.flush()
                print(log_path.read_text()[-800:], file=sys.stderr)
                die("Xray не поднял SOCKS-инбаунд (см. лог выше)")
            exit_ip = curl(IP_URL, port, [], args.timeout)
            if not exit_ip:
                die("не удалось получить exit IP через туннель")
            print(f"exit ip  : {exit_ip}")
            if args.speed:
                started = time.monotonic()
                stats = curl(
                    SPEED_URL, port, ["-o", "/dev/null", "-w", "%{size_download}"],
                    max(args.timeout, 60),
                )
                elapsed = time.monotonic() - started
                try:
                    received = float(stats)
                except ValueError:
                    die(f"замер скорости не удался: {stats!r}")
                if received <= 0 or elapsed <= 0:
                    die("замер скорости не удался: 0 байт")
                note = "" if received >= SPEED_BYTES else " (загрузка не завершилась, средняя)"
                print(
                    f"speed    : {received / 1e6 / elapsed:.2f} MB/s "
                    f"({received * 8 / 1e6 / elapsed:.0f} Mbit/s, "
                    f"{received / 1e6:.1f} MB за {elapsed:.1f}s){note}"
                )
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
