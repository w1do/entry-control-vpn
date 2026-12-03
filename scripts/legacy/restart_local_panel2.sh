#!/usr/bin/env bash
set -euo pipefail
cd /home/dev/vpn
if [ -f /tmp/local-panel.pid ]; then kill $(cat /tmp/local-panel.pid) 2>/dev/null || true; fi
sleep 1
. /tmp/panel-local.env
rm -f backend/panel-local.db backend/panel-local.db-wal backend/panel-local.db-shm
cd backend
setsid nohup ../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080 --log-level info > /tmp/local-panel.log 2>&1 < /dev/null &
echo $! > /tmp/local-panel.pid
sleep 5
ss -lntp | grep 8080
curl -s -m 8 http://127.0.0.1:8080/healthz; echo
tail -3 /tmp/local-panel.log
