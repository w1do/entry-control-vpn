#!/usr/bin/env bash
# =============================================================================
# Обратные SSH-туннели «узел -> панель» для standalone-развёртывания.
#
# Каждый узел получает на своём 127.0.0.1:18080 доступ к панели на этом хосте:
#   node 127.0.0.1:18080  ->  host 127.0.0.1:${PANEL_PORT}  ->  container :8000
#
# Запуск (в foreground, под systemd/nohup — на ваш выбор):
#   SSH_KEY=~/.ssh/id_ed25519 ./deploy/standalone/tunnels.sh
#
# Переменные:
#   PANEL_PORT  порт панели на этом хосте (по умолчанию 8010)
#   SSH_KEY     приватный ключ для root@узел (по умолчанию ~/.ssh/id_ed25519)
#   NODES       список "имя=ip" через пробел
#
# Каждый туннель перезапускается сам. Если sshd на узле держит 18080 после
# обрыва, порт освобождается через отдельное SSH-подключение.
# =============================================================================
set -euo pipefail

PANEL_PORT="${PANEL_PORT:-8010}"
SSH_KEY="${SSH_KEY:-$HOME/.ssh/id_ed25519}"
NODES="${NODES:-lv-entry=168.222.255.63 us-den=45.66.164.33 us-vlad=45.66.164.9}"

if [ ! -r "$SSH_KEY" ]; then
  echo "SSH key not readable: $SSH_KEY" >&2
  echo "Set SSH_KEY=/path/to/key or copy the key that can log in to the nodes." >&2
  exit 1
fi

pids=()
cleanup() {
  echo "stopping tunnels..."
  for pid in "${pids[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

supervise() {
  local name="$1" host="$2"
  local log="/tmp/tunnel-$name.log"

  free_remote_port() {
    ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=8 \
      -i "$SSH_KEY" "root@$host" \
      'pids=$(ss -lntp 2>/dev/null | grep ":18080" | grep -o "pid=[0-9]*" | cut -d= -f2 | sort -u); [ -n "$pids" ] && kill -9 $pids; true' \
      </dev/null >/dev/null 2>&1 || true
  }

  echo "tunnel $name -> root@$host:18080 => 127.0.0.1:$PANEL_PORT (log: $log)"
  while true; do
    ssh -N -R "127.0.0.1:18080:127.0.0.1:$PANEL_PORT" \
      -o ExitOnForwardFailure=yes \
      -o ServerAliveInterval=10 -o ServerAliveCountMax=3 \
      -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 \
      -i "$SSH_KEY" "root@$host" </dev/null >>"$log" 2>&1
    free_remote_port
    sleep 5
  done
}

for item in $NODES; do
  name="${item%%=*}"
  host="${item#*=}"
  if [ -z "$name" ] || [ -z "$host" ] || [ "$name" = "$item" ]; then
    echo "bad NODES item: $item (expected name=ip)" >&2
    exit 1
  fi
  supervise "$name" "$host" &
  pids+=("$!")
done

wait
