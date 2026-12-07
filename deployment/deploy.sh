#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/var/www/exam-portal"
VENV_DIR="$APP_DIR/.venv"

cd "$APP_DIR"

UV_BIN="$(command -v uv || true)"
if [ -z "$UV_BIN" ]; then
    for candidate in /usr/local/bin/uv /usr/bin/uv /snap/bin/uv "$HOME/.local/bin/uv"; do
        if [ -x "$candidate" ]; then
            UV_BIN="$candidate"
            break
        fi
    done
fi

if [ -z "$UV_BIN" ]; then
    echo "Error: 'uv' is not installed or not found on PATH." >&2
    exit 1
fi

echo "Syncing dependencies with uv ($UV_BIN)..."
UV_PROJECT_ENVIRONMENT="$VENV_DIR" "$UV_BIN" sync --no-dev --frozen

echo "Ensuring writable directories for www-data..."
mkdir -p "$APP_DIR/logs" "$APP_DIR/media" "$APP_DIR/staticfiles"
chown -R www-data:www-data "$APP_DIR"

echo "Restarting exam-portal service (entrypoint.sh will run migrate, ensure_superuser, and collectstatic)..."
sudo systemctl restart exam-portal
sudo nginx -t
sudo systemctl reload nginx

echo "Deployment complete!"
