#!/bin/sh
set -u

ENV_FILE="${ENV_FILE:-/config/.env}"
TUNNEL_TARGET="${TUNNEL_TARGET:-http://app:8000}"
APP_INTERNAL_URL="${APP_INTERNAL_URL:-http://app:8000}"
FIFO="/tmp/cloudflared.fifo"
CF_PID=""
LAST_URL=""

cleanup() {
    if [ -n "$CF_PID" ] && kill -0 "$CF_PID" 2>/dev/null; then
        kill "$CF_PID" 2>/dev/null || true
        wait "$CF_PID" 2>/dev/null || true
    fi
    rm -f "$FIFO"
    exit 0
}

trap cleanup TERM INT

update_env_file() {
    url="$1"
    if [ ! -f "$ENV_FILE" ]; then
        printf 'PUBLIC_BASE_URL=%s\nWEBAPP_URL=%s/webapp/index.html\n' "$url" "$url" > "$ENV_FILE"
        return 0
    fi

    tmp="/tmp/.env.updated.$$"
    if awk -v base="$url" -v webapp="${url}/webapp/index.html" '
        BEGIN { seen_base=0; seen_web=0 }
        /^PUBLIC_BASE_URL=/ { print "PUBLIC_BASE_URL=" base; seen_base=1; next }
        /^WEBAPP_URL=/      { print "WEBAPP_URL=" webapp; seen_web=1; next }
        { print }
        END {
            if (!seen_base) print "PUBLIC_BASE_URL=" base
            if (!seen_web)  print "WEBAPP_URL=" webapp
        }
    ' "$ENV_FILE" > "$tmp"; then
        # Overwrite in-place to preserve the bind-mounted file inode
        cat "$tmp" > "$ENV_FILE"
        rm -f "$tmp"
        printf '[tunnel-sync] Updated %s with %s\n' "$ENV_FILE" "$url"
    else
        rm -f "$tmp"
        printf '[tunnel-sync] Failed to update %s\n' "$ENV_FILE" >&2
        return 1
    fi
}

notify_app() {
    url="$1"
    payload=$(printf '{"channel":"production","production_url":"%s/api/telebirr/webhook","public_base_url":"%s"}' "$url" "$url")
    admin_token="${ADMIN_API_TOKEN:-}"
    if [ -z "$admin_token" ] && [ -f "$ENV_FILE" ]; then
        admin_token=$(awk -F= '/^ADMIN_API_TOKEN=/{print substr($0, index($0,$2)); exit}' "$ENV_FILE" || true)
    fi
    if [ -z "$admin_token" ]; then
        printf '[tunnel-sync] ADMIN_API_TOKEN not set; skipping HTTP sync (app reads %s)\n' "$ENV_FILE" >&2
        return 0
    fi
    i=0
    while [ "$i" -lt 30 ]; do
        if curl -fsS -X POST "${APP_INTERNAL_URL}/api/telebirr/channel/config" \
            -H "Content-Type: application/json" \
            -H "X-Admin-Token: ${admin_token}" \
            -d "$payload" >/dev/null 2>&1; then
            printf '[tunnel-sync] Synced live URL to app: %s\n' "$url"
            return 0
        fi
        i=$((i + 1))
        sleep 2
    done
    printf '[tunnel-sync] Timed out notifying app (app will still read %s)\n' "$ENV_FILE" >&2
}

sync_url() {
    url="$1"
    update_env_file "$url"
    notify_app "$url"
}

while true; do
    rm -f "$FIFO"
    mkfifo "$FIFO"

    printf '[tunnel-sync] Starting cloudflared quick tunnel -> %s\n' "$TUNNEL_TARGET"
    cloudflared tunnel --no-autoupdate --url "$TUNNEL_TARGET" > "$FIFO" 2>&1 &
    CF_PID=$!

    while IFS= read -r line; do
        printf '%s\n' "$line"
        case "$line" in
            *trycloudflare.com*)
                url=$(printf '%s\n' "$line" | sed -n 's|.*\(https://[a-zA-Z0-9-]*\.trycloudflare\.com\).*|\1|p')
                if [ -n "$url" ] && [ "$url" != "https://api.trycloudflare.com" ] && [ "$url" != "$LAST_URL" ]; then
                    LAST_URL="$url"
                    sync_url "$url" &
                fi
                ;;
        esac
    done < "$FIFO"

    wait "$CF_PID" || true
    CF_PID=""
    rm -f "$FIFO"
    printf '[tunnel-sync] cloudflared exited; restarting in 5s...\n'
    sleep 5
done
