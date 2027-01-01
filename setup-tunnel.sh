#!/bin/sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CF_DIR="$ROOT_DIR/lowbid/cloudflared"
ENV_FILE="$ROOT_DIR/lowbid/.env"
EXAMPLE_ENV="$ROOT_DIR/lowbid/.env.example"

DOMAIN="${PUBLIC_DOMAIN:-gibichereta.com.et}"
TUNNEL_NAME="${CLOUDFLARE_TUNNEL_NAME:-gbcrt}"
API_HOST="api.${DOMAIN}"
ADMIN_HOST="admin.${DOMAIN}"

if [ "$(id -u)" -eq 0 ]; then
    SUDO=""
elif command -v sudo >/dev/null 2>&1; then
    SUDO="sudo"
elif command -v doas >/dev/null 2>&1; then
    SUDO="doas"
else
    SUDO=""
fi

if docker info >/dev/null 2>&1; then
    DOCKER="docker"
elif [ -n "$SUDO" ] && $SUDO docker info >/dev/null 2>&1; then
    DOCKER="$SUDO docker"
else
    echo "ERROR: Docker daemon is not reachable. Run 'sh launch.sh' first or start Docker." >&2
    exit 1
fi

mkdir -p "$CF_DIR"

if [ ! -f "$ENV_FILE" ] && [ -f "$EXAMPLE_ENV" ]; then
    cp "$EXAMPLE_ENV" "$ENV_FILE"
fi

cf_run() {
    $DOCKER run --rm -it \
        -u "$(id -u):$(id -g)" \
        -e HOME=/tmp/cfhome \
        -v "$CF_DIR:/tmp/cfhome/.cloudflared" \
        cloudflare/cloudflared:latest "$@"
}

echo "==> Setting up locally-managed Cloudflare Tunnel '$TUNNEL_NAME' for $DOMAIN"
echo "    Credentials will be stored in: $CF_DIR (gitignored)"

# 1. Authenticate if cert.pem is missing
if [ ! -f "$CF_DIR/cert.pem" ]; then
    echo ""
    echo "==> Step 1: Cloudflare Login"
    echo "    Copy the URL below and open it in a browser to authorize $DOMAIN:"
    cf_run tunnel login
fi

# 2. Create tunnel if no credentials JSON exists yet
CRED_FILE=$(find "$CF_DIR" -maxdepth 1 -name "*.json" | head -n 1 || true)
if [ -z "$CRED_FILE" ]; then
    echo ""
    echo "==> Step 2: Creating tunnel '$TUNNEL_NAME'..."
    if ! cf_run tunnel create "$TUNNEL_NAME"; then
        echo "    Tunnel '$TUNNEL_NAME' already exists on Cloudflare without local credentials; recreating..."
        cf_run tunnel cleanup "$TUNNEL_NAME" || true
        cf_run tunnel delete -f "$TUNNEL_NAME"
        cf_run tunnel create "$TUNNEL_NAME"
    fi
    CRED_FILE=$(find "$CF_DIR" -maxdepth 1 -name "*.json" | head -n 1 || true)
fi

if [ -z "$CRED_FILE" ]; then
    echo "ERROR: No tunnel credentials JSON found in $CF_DIR." >&2
    exit 1
fi

TUNNEL_UUID=$(basename "$CRED_FILE" .json)
echo "==> Using tunnel UUID: $TUNNEL_UUID"

# 3. Route DNS for apex domain + api + admin subdomains
echo ""
echo "==> Step 3: Routing Cloudflare DNS records..."
for host in "$DOMAIN" "$API_HOST" "$ADMIN_HOST"; do
    echo "    Routing $host -> $TUNNEL_NAME"
    cf_run tunnel route dns -f "$TUNNEL_NAME" "$host"
done

# 4. Write Docker-ready config.yml
cat > "$CF_DIR/config.yml" <<EOF
tunnel: $TUNNEL_UUID
credentials-file: /etc/cloudflared/${TUNNEL_UUID}.json

ingress:
  - hostname: $DOMAIN
    service: http://app:8000
  - hostname: $API_HOST
    service: http://app:8000
  - hostname: $ADMIN_HOST
    service: http://app:8000
  - service: http_status:404
EOF

echo "==> Wrote $CF_DIR/config.yml"

# 5. Update lowbid/.env with domain & tunnel settings
set_env_var() {
    key="$1"
    val="$2"
    if [ ! -f "$ENV_FILE" ]; then
        printf '%s=%s\n' "$key" "$val" > "$ENV_FILE"
        return 0
    fi
    if grep -q "^${key}=" "$ENV_FILE"; then
        tmp="${ENV_FILE}.tmp.$$"
        awk -v k="$key" -v v="$val" 'BEGIN{FS=OFS="="} $1==k{$0=k "=" v} {print}' "$ENV_FILE" > "$tmp" && cat "$tmp" > "$ENV_FILE" && rm -f "$tmp"
    else
        printf '%s=%s\n' "$key" "$val" >> "$ENV_FILE"
    fi
}

set_env_var "PUBLIC_DOMAIN" "$DOMAIN"
set_env_var "PUBLIC_BASE_URL" "https://${DOMAIN}"
set_env_var "WEBAPP_URL" "https://${DOMAIN}/webapp/index.html"
set_env_var "TELEBIRR_WEBHOOK_URL" "https://${API_HOST}/api/telebirr/webhook"
set_env_var "CLOUDFLARE_TUNNEL_NAME" "$TUNNEL_NAME"

echo ""
echo "================================================================"
echo "  Cloudflare Tunnel '$TUNNEL_NAME' is configured!"
echo "================================================================"
echo "  Routes:    https://${DOMAIN}"
echo "             https://${API_HOST}"
echo "             https://${ADMIN_HOST}"
echo "  Config:    $CF_DIR/config.yml"
echo "  Next step: sh launch.sh"
echo "================================================================"
