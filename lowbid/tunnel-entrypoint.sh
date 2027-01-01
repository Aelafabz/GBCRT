#!/bin/sh
set -u

CF_PID=""
TUNNEL_CONFIG="${CLOUDFLARE_CONFIG_FILE:-/etc/cloudflared/config.yml}"
TUNNEL_NAME="${CLOUDFLARE_TUNNEL_NAME:-gbcrt}"
TUNNEL_TOKEN="${CLOUDFLARE_TUNNEL_TOKEN:-}"

cleanup() {
    if [ -n "$CF_PID" ] && kill -0 "$CF_PID" 2>/dev/null; then
        kill "$CF_PID" 2>/dev/null || true
        wait "$CF_PID" 2>/dev/null || true
    fi
    exit 0
}

trap cleanup TERM INT

while true; do
    if [ -f "$TUNNEL_CONFIG" ]; then
        printf '[cloudflared] Starting locally-managed tunnel (%s)...\n' "$TUNNEL_NAME"
        cloudflared tunnel --no-autoupdate --config "$TUNNEL_CONFIG" run "$TUNNEL_NAME" &
    elif [ -n "$TUNNEL_TOKEN" ]; then
        printf '[cloudflared] Starting token-managed tunnel...\n'
        cloudflared tunnel --no-autoupdate run --token "$TUNNEL_TOKEN" &
    else
        printf '[cloudflared] No %s or CLOUDFLARE_TUNNEL_TOKEN found. Run setup-tunnel.sh first.\n' "$TUNNEL_CONFIG" >&2
        sleep 30
        continue
    fi

    CF_PID=$!
    wait "$CF_PID" || true
    CF_PID=""
    printf '[cloudflared] cloudflared exited; restarting in 5s...\n'
    sleep 5
done
