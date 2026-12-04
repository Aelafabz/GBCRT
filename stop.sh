#!/bin/sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REMOVE_VOLUMES=0

for arg in "$@"; do
    case "$arg" in
        -v|--volumes)
            REMOVE_VOLUMES=1
            ;;
        -h|--help)
            cat <<'EOF'
Usage: sh stop.sh [OPTIONS]

Stops all Gibi Chereta / Lowbid backend, database, cache, tunnel, and mock processes.

Options:
  -v, --volumes   Also remove Docker volumes (WARNING: deletes Postgres & Redis data)
  -h, --help      Show this help message
EOF
            exit 0
            ;;
        *)
            echo "Unknown option: $arg (use --help for usage)" >&2
            exit 1
            ;;
    esac
done

if [ "$(id -u)" -eq 0 ]; then
    SUDO=""
elif command -v sudo >/dev/null 2>&1; then
    SUDO="sudo"
elif command -v doas >/dev/null 2>&1; then
    SUDO="doas"
else
    SUDO=""
fi

echo "==> Stopping Gibi Chereta / Lowbid services..."

# 1. Stop Docker Compose stacks (root project + mock profile + standalone lowbid project)
DOCKER=""
if command -v docker >/dev/null 2>&1; then
    if docker info >/dev/null 2>&1; then
        DOCKER="docker"
    elif [ -n "$SUDO" ] && $SUDO docker info >/dev/null 2>&1; then
        DOCKER="$SUDO docker"
    fi
fi

if [ -n "$DOCKER" ] && $DOCKER compose version >/dev/null 2>&1; then
    cd "$ROOT_DIR"
    if [ "$REMOVE_VOLUMES" -eq 1 ]; then
        echo "==> Stopping Docker Compose stack and removing volumes..."
        $DOCKER compose --profile mock -f "$ROOT_DIR/docker-compose.yml" down --remove-orphans --volumes || true
        $DOCKER compose -f "$ROOT_DIR/lowbid/docker-compose.yml" down --remove-orphans --volumes || true
    else
        echo "==> Stopping Docker Compose stack (preserving database volumes)..."
        $DOCKER compose --profile mock -f "$ROOT_DIR/docker-compose.yml" down --remove-orphans || true
        $DOCKER compose -f "$ROOT_DIR/lowbid/docker-compose.yml" down --remove-orphans || true
    fi
else
    echo "==> Docker daemon not running or inaccessible; skipping Docker Compose teardown."
fi

# 2. Stop any locally-started host processes (uvicorn / cloudflared / mock_server)
stop_matching_procs() {
    label="$1"
    pattern="$2"
    pids=$( (ps -eo pid,args 2>/dev/null || ps w 2>/dev/null || ps) | awk -v pat="$pattern" '
        $0 ~ pat && $0 !~ /awk/ && $1 ~ /^[0-9]+$/ { print $1 }
    ' )
    if [ -n "$pids" ]; then
        echo "==> Stopping host $label process(es): $pids"
        for pid in $pids; do
            if [ "$pid" != "$$" ]; then
                kill "$pid" 2>/dev/null || $SUDO kill "$pid" 2>/dev/null || true
            fi
        done
        sleep 1
        for pid in $pids; do
            if [ "$pid" != "$$" ] && kill -0 "$pid" 2>/dev/null; then
                kill -9 "$pid" 2>/dev/null || $SUDO kill -9 "$pid" 2>/dev/null || true
            fi
        done
    fi
}

stop_matching_procs "uvicorn" "uvicorn main:app"
stop_matching_procs "cloudflared" "cloudflared tunnel.*(localhost|127[.]0[.]0[.]1):8000"
stop_matching_procs "mock_server" "telebirr-forwarder/mock_server[.]py"

echo "==> All server processes stopped."
