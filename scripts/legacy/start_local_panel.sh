#!/usr/bin/env bash
set -euo pipefail
cd /home/dev/vpn
PY=/home/dev/vpn/.venv/bin/python
if [ ! -f /tmp/panel-local.env ]; then
  ENC="$($PY -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
  SEC="$($PY -c 'import secrets; print(secrets.token_hex(32))')"
  cat > /tmp/panel-local.env <<EOF
export ADMIN=admin@vpn.local
export PASSWORD=Panel-Demo-2026!
export SECRET_KEY=$SEC
export ENCRYPTION_KEY=$ENC
export DATABASE_URL=sqlite+aiosqlite:////home/dev/vpn/backend/panel-local.db
export SESSION_COOKIE_SECURE=false
export SCHEDULER_ENABLED=true
export AUTO_CREATE_SCHEMA=true
export PUBLIC_BASE_URL=http://127.0.0.1:18080
export METRICS_TOKEN=local-metrics-token
export APP_ENV=local
EOF
fi
. /tmp/panel-local.env
rm -rf backend/app/static
mkdir -p backend/app/static
cp -r frontend/dist/. backend/app/static/
cd backend
setsid nohup ../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080 --log-level info > /tmp/local-panel.log 2>&1 < /dev/null &
echo $! > /tmp/local-panel.pid
sleep 4
curl -s -m 8 http://127.0.0.1:8080/healthz; echo
echo "panel_pid=$(cat /tmp/local-panel.pid)"
