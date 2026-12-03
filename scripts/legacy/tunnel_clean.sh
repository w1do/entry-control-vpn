#!/usr/bin/env bash
pkill -f 'R 127.0.0.1:18080' 2>/dev/null || true
pkill -f 'ControlMaster=yes' 2>/dev/null || true
rm -f /tmp/vps-ctl.sock
sleep 1
setsid nohup ssh -N -R 127.0.0.1:18080:127.0.0.1:8080   -o KexAlgorithms=curve25519-sha256   -o ExitOnForwardFailure=yes   -o ServerAliveInterval=20   -o ServerAliveCountMax=3   -o StrictHostKeyChecking=no   -i /home/dev/.ssh/id_ed25519 root@185.245.107.19 > /tmp/reverse-tunnel.log 2>&1 < /dev/null &
echo $! > /tmp/reverse-tunnel.pid
sleep 3
ss -lntp 2>/dev/null | grep 18080 && echo tunnel_listening || echo tunnel_missing
