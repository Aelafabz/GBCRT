#!/bin/sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ENV_FILE="$ROOT_DIR/lowbid/.env"
EXAMPLE_ENV="$ROOT_DIR/lowbid/.env.example"
APP_PORT="${APP_PORT:-8000}"

if [ "$(id -u)" -eq 0 ]; then
    SUDO=""
elif command -v sudo >/dev/null 2>&1; then
    SUDO="sudo"
elif command -v doas >/dev/null 2>&1; then
    SUDO="doas"
else
    SUDO=""
fi

echo "==> Preparing Gibi Chereta / Lowbid + Telebirr stack..."

# 1. Alpine Linux package & OpenRC Docker setup
if [ -f /etc/alpine-release ]; then
    echo "==> Detected Alpine Linux ($(cat /etc/alpine-release))"
    if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
        echo "==> Installing Docker, Docker Compose plugin, and curl..."
        if [ -f /etc/apk/repositories ]; then
            $SUDO sed -i -E 's|^#[[:space:]]*(https?://.*/community)$|\1|' /etc/apk/repositories || true
        fi
        $SUDO apk update
        $SUDO apk add --no-cache docker docker-cli-compose curl
    fi

    if command -v rc-update >/dev/null 2>&1; then
        $SUDO rc-update add docker default >/dev/null 2>&1 || true
    fi
    if command -v rc-service >/dev/null 2>&1; then
        $SUDO rc-service docker status >/dev/null 2>&1 || $SUDO rc-service docker start
    elif command -v service >/dev/null 2>&1; then
        $SUDO service docker status >/dev/null 2>&1 || $SUDO service docker start
    fi

    if [ "$(id -u)" -ne 0 ] && command -v addgroup >/dev/null 2>&1; then
        $SUDO addgroup "${USER:-$(whoami)}" docker >/dev/null 2>&1 || true
    fi
else
    if ! command -v docker >/dev/null 2>&1; then
        echo "ERROR: docker is not installed. Please install Docker and Docker Compose." >&2
        exit 1
    fi
fi

# Determine whether docker requires sudo in the current shell session
if docker info >/dev/null 2>&1; then
    DOCKER="docker"
elif [ -n "$SUDO" ] && $SUDO docker info >/dev/null 2>&1; then
    DOCKER="$SUDO docker"
else
    echo "==> Waiting for Docker daemon to become ready..."
    i=0
    DOCKER="docker"
    while [ "$i" -lt 15 ]; do
        if docker info >/dev/null 2>&1; then
            DOCKER="docker"
            break
        elif [ -n "$SUDO" ] && $SUDO docker info >/dev/null 2>&1; then
            DOCKER="$SUDO docker"
            break
        fi
        i=$((i + 1))
        sleep 2
    done
    if ! $DOCKER info >/dev/null 2>&1; then
        echo "ERROR: Docker daemon is not reachable." >&2
        exit 1
    fi
fi

if ! $DOCKER compose version >/dev/null 2>&1; then
    echo "ERROR: 'docker compose' plugin is missing." >&2
    exit 1
fi

# 2. Ensure lowbid/.env exists as a regular file before bind-mounting
if [ -d "$ENV_FILE" ]; then
    echo "ERROR: $ENV_FILE is a directory (likely from an earlier Docker mount). Remove it and retry." >&2
    exit 1
fi
if [ ! -f "$ENV_FILE" ]; then
    cp "$EXAMPLE_ENV" "$ENV_FILE"
    echo "==> Created $ENV_FILE from .env.example"
fi

# Ensure security secrets exist in lowbid/.env (generate random values if missing or placeholder)
gen_secret() {
    if command -v python3 >/dev/null 2>&1; then
        python3 -c "import secrets; print(secrets.token_urlsafe(24))"
    elif command -v openssl >/dev/null 2>&1; then
        openssl rand -base64 24 | tr -d '/+=' | head -c 32
    else
        tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32
    fi
}

ensure_env_secret() {
    key="$1"
    placeholder="$2"
    cur=$(awk -F= -v k="$key" '$1==k{print substr($0, index($0,$2)); exit}' "$ENV_FILE" || true)
    if [ -z "$cur" ] || [ "$cur" = "$placeholder" ]; then
        val=$(gen_secret)
        if grep -q "^${key}=" "$ENV_FILE"; then
            tmp="${ENV_FILE}.tmp.$$"
            awk -v k="$key" -v v="$val" 'BEGIN{FS=OFS="="} $1==k{$0=k "=" v} {print}' "$ENV_FILE" > "$tmp" && cat "$tmp" > "$ENV_FILE" && rm -f "$tmp"
        else
            printf '%s=%s\n' "$key" "$val" >> "$ENV_FILE"
        fi
        echo "==> Generated $key in $ENV_FILE"
    fi
}

ensure_env_secret "TELEBIRR_ENCRYPTION_KEY" "replace-with-random-32-byte-secret"
ensure_env_secret "URL_SYNC_KEY" "replace-with-random-url-sync-key"
ensure_env_secret "TELEBIRR_API_KEY" "replace-with-random-mobile-api-key"
ensure_env_secret "ADMIN_DASHBOARD_PASSWORD" "replace-with-strong-admin-password"
ensure_env_secret "ADMIN_API_TOKEN" "replace-with-random-admin-api-token"
ensure_env_secret "ADMIN_SESSION_SECRET" "replace-with-random-session-secret"

# Clean up containers only if previously launched directly from lowbid/ to avoid container_name conflict
existing_proj=$($DOCKER inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' lub_postgres 2>/dev/null || true)
if [ "$existing_proj" = "lowbid" ]; then
    echo "==> Stopping standalone lowbid compose containers to migrate to root compose project..."
    $DOCKER compose -f "$ROOT_DIR/lowbid/docker-compose.yml" down --remove-orphans
fi

# Ensure lowbid/cloudflared exists as a directory before bind-mounting
mkdir -p "$ROOT_DIR/lowbid/cloudflared"

# Record current PUBLIC_BASE_URL before starting so we can detect the fresh tunnel URL
OLD_URL=$(awk -F= '/^PUBLIC_BASE_URL=/{print $2; exit}' "$ENV_FILE" || true)

echo "==> Building and starting db, redis, app, and cloudflared..."
cd "$ROOT_DIR"
$DOCKER compose up -d --build --remove-orphans

echo "==> Waiting for backend health check (http://127.0.0.1:${APP_PORT}/health)..."
i=0
healthy=0
while [ "$i" -lt 45 ]; do
    if command -v curl >/dev/null 2>&1; then
        if curl -fsS "http://127.0.0.1:${APP_PORT}/health" >/dev/null 2>&1; then
            healthy=1
            break
        fi
    else
        if $DOCKER exec lub_app python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" >/dev/null 2>&1; then
            healthy=1
            break
        fi
    fi
    i=$((i + 1))
    sleep 2
done

if [ "$healthy" -ne 1 ]; then
    echo "ERROR: Backend did not become healthy in time. Logs:" >&2
    $DOCKER compose logs --tail=60 app >&2
    exit 1
fi

TUNNEL_TOKEN=$(awk -F= '/^CLOUDFLARE_TUNNEL_TOKEN=/{print substr($0, index($0,$2)); exit}' "$ENV_FILE" || true)
WEBHOOK_URL=$(awk -F= '/^TELEBIRR_WEBHOOK_URL=/{print substr($0, index($0,$2)); exit}' "$ENV_FILE" || true)

if [ -f "$ROOT_DIR/lowbid/cloudflared/config.yml" ] || [ -n "$TUNNEL_TOKEN" ]; then
    NEW_URL=$(awk -F= '/^PUBLIC_BASE_URL=/{print $2; exit}' "$ENV_FILE" || true)
    NEW_URL="${NEW_URL:-https://gibichereta.com.et}"
    echo "==> Named Cloudflare Tunnel configured for ${NEW_URL}"
else
    echo "==> Waiting for Cloudflare Quick Tunnel URL to sync into $ENV_FILE..."
    NEW_URL=""
    i=0
    while [ "$i" -lt 30 ]; do
        CUR_URL=$(awk -F= '/^PUBLIC_BASE_URL=/{print $2; exit}' "$ENV_FILE" || true)
        case "$CUR_URL" in
            https://*.trycloudflare.com)
                if [ "$CUR_URL" != "$OLD_URL" ] || $DOCKER logs --tail=30 lub_cloudflared 2>&1 | grep -q "Synced live URL to app: $CUR_URL"; then
                    NEW_URL="$CUR_URL"
                    break
                fi
                ;;
        esac
        i=$((i + 1))
        sleep 2
    done

    if [ -z "$NEW_URL" ]; then
        NEW_URL=$(awk -F= '/^PUBLIC_BASE_URL=/{print $2; exit}' "$ENV_FILE" || true)
        echo "WARNING: Timed out waiting for a new trycloudflare.com URL. Check: docker logs lub_cloudflared" >&2
    fi
fi

WEBHOOK_URL="${WEBHOOK_URL:-${NEW_URL}/api/telebirr/webhook}"

echo ""
echo "================================================================"
echo "  Stack is UP and ready for testing!"
echo "================================================================"
echo "  Local Dashboard:   http://localhost:${APP_PORT}/dashboard"
if [ -n "$NEW_URL" ]; then
    echo "  Public URL:        ${NEW_URL}"
    echo "  Public Dashboard:  ${NEW_URL}/dashboard"
    echo "  Android Webhook:   ${WEBHOOK_URL}"
    echo "  Telegram WebApp:   ${NEW_URL}/webapp/index.html"
fi
echo "  Env file synced:   ${ENV_FILE}"
echo "================================================================"
echo "  On power outages / reboots: Alpine OpenRC starts Docker,"
echo "  Docker restarts db/redis/app/cloudflared automatically, and"
echo "  lub_cloudflared updates lowbid/.env + live app URL."
echo "================================================================"
