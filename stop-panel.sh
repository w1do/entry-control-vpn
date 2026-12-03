#!/usr/bin/env bash
set -uo pipefail
for f in /tmp/panel-local.pid /tmp/tunnel-nl.pid /tmp/tunnel-usa.pid /tmp/tunnel-vlad.pid /tmp/tunnel-vladusa.pid; do
  [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null || true
done
pkill -f 'tunnel-supervisor' 2>/dev/null || true
pkill -f 'ssh -N -R 127.0.0.1:18080' 2>/dev/null || true
echo stopped
