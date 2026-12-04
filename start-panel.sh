#!/usr/bin/env bash
# Local panel (not Dokploy) on 127.0.0.1:8010 + reverse SSH tunnels to the VPS.
#
# Tunnels use the SSH key and reconnect automatically. If a node's :22 becomes
# blocked from this network, point JUMP at a reachable node and pass it as the
# third argument of start_tunnel. Every node exposes the panel as
# 127.0.0.1:18080 for its agent.
set -euo pipefail
ROOT=/home/dev/vpn
PORT=8010
KEY=/home/dev/.ssh/id_ed25519
JUMP=root@45.66.164.33

python3 - <<'PY'
from pathlib import Path
env = {}
for line in Path("/home/dev/vpn/deploy/.env").read_text().splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, _, v = line.partition("=")
        env[k] = v
env.update({
    "DATABASE_URL": "sqlite+aiosqlite:////home/dev/vpn/backend/panel-local.db",
    "PUBLIC_BASE_URL": "http://127.0.0.1:18080",
    "SESSION_COOKIE_SECURE": "false",
    "APP_ENV": "local",
    "SCHEDULER_ENABLED": "true",
    "AUTO_CREATE_SCHEMA": "false",
    "ARTIFACTS_DIR": "/home/dev/vpn/artifacts",
})
Path("/tmp/panel-local.env").write_text("\n".join(f"export {k}={v!r}" for k, v in env.items()) + "\n")
PY

# --- panel ---
if [ -f /tmp/panel-local.pid ]; then kill "$(cat /tmp/panel-local.pid)" 2>/dev/null || true; fi
. /tmp/panel-local.env
cd "$ROOT/backend"
setsid nohup ../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$PORT" > /tmp/local-panel.log 2>&1 < /dev/null &
echo $! > /tmp/panel-local.pid
sleep 4

# --- tunnels ---
stop_tunnels() {
  pkill -f 'tunnel-supervisor' 2>/dev/null || true
  pkill -f 'ssh -N -R 127.0.0.1:18080' 2>/dev/null || true
}
stop_tunnels

start_tunnel() {
  local name="$1" target="$2" jump="$3"
  local jump_opt=()
  [ -n "$jump" ] && jump_opt=(-J "$jump")
  : > "/tmp/tunnel-$name.log"
  setsid nohup bash -c '
    name="$1"; target="$2"; port="$3"; key="$4"; shift 4
    # A tunnel that dies abruptly leaves sshd holding 18080 on the node for a
    # while, so the next attempt fails with "remote port forwarding failed".
    # Free the port over a fresh connection before retrying.
    free_remote_port() {
      ssh "$@" -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=8 -i "$key" \
        root@"$target" \
        '"'"'pids=$(ss -lntp 2>/dev/null | grep ":18080" | grep -o "pid=[0-9]*" | cut -d= -f2 | sort -u); [ -n "$pids" ] && kill -9 $pids; true'"'"' \
        </dev/null >/dev/null 2>&1 || true
    }
    while true; do
      ssh -N -R 127.0.0.1:18080:127.0.0.1:"$port" "$@" \
        -o ExitOnForwardFailure=yes -o ServerAliveInterval=10 -o ServerAliveCountMax=3 \
        -o StrictHostKeyChecking=no -o ConnectTimeout=10 -i "$key" \
        root@"$target" </dev/null >>/tmp/tunnel-"$name".log 2>&1
      free_remote_port "$@"
      sleep 5
    done
  ' tunnel-supervisor-"$name" "$name" "$target" "$PORT" "$KEY" "${jump_opt[@]}" >/dev/null 2>&1 &
  echo $! > "/tmp/tunnel-$name.pid"
}

start_tunnel lv-entry 168.222.255.63 ""      # lv-entry (Latvia entry for Den + Vlad)
start_tunnel us-den    45.66.164.33  ""      # us-den  (exit for Den)
start_tunnel us-vlad   45.66.164.9   ""      # us-vlad (exit for Vlad)

sleep 5
curl -s -m 5 "http://127.0.0.1:$PORT/healthz"; echo
echo "panel: http://127.0.0.1:$PORT  (log: /tmp/local-panel.log)"
for n in lv-entry us-den us-vlad; do
  printf 'tunnel %-8s ' "$n"
  tail -n 1 "/tmp/tunnel-$n.log" 2>/dev/null | cut -c1-100 || true
done
