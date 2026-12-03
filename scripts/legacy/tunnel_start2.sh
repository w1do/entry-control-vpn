#!/usr/bin/env bash
set -uo pipefail
pkill -f 'ssh -N -R 127.0.0.1:18080' 2>/dev/null || true
sleep 1
setsid ssh -N -R 127.0.0.1:18080:127.0.0.1:8080   -o KexAlgorithms=curve25519-sha256   -o ExitOnForwardFailure=yes   -o ServerAliveInterval=15   -o ServerAliveCountMax=3   -o StrictHostKeyChecking=no   -i /home/dev/.ssh/id_ed25519   root@185.245.107.19 < /dev/null > /tmp/reverse-tunnel.log 2>&1 &
echo $! > /tmp/reverse-tunnel.pid
sleep 5
if kill -0 "$(cat /tmp/reverse-tunnel.pid)" 2>/dev/null; then echo "tunnel_running pid=$(cat /tmp/reverse-tunnel.pid)"; else echo tunnel_died; cat /tmp/reverse-tunnel.log; fi
