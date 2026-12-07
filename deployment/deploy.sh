#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/var/www/exam-portal"
VENV_DIR="$APP_DIR/.venv"

cd "$APP_DIR"

if command -v uv >/dev/null 2>&1; then
    echo "Detected 'uv'. Syncing dependencies with uv..."
    UV_PROJECT_ENVIRONMENT="$VENV_DIR" uv sync --no-dev --frozen
elif command -v python3 >/dev/null 2>&1 || command -v python >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3 || command -v python)"
    echo "Detected '$PYTHON_BIN'. Managing virtual environment with pip..."

    if [ ! -d "$VENV_DIR" ]; then
        echo "Creating virtual environment at $VENV_DIR..."
        "$PYTHON_BIN" -m venv "$VENV_DIR"
    fi

    "$VENV_DIR/bin/pip" install --upgrade pip
    "$VENV_DIR/bin/pip" install -r requirements.txt
else
    echo "Error: Neither 'uv' nor 'python3'/'python' is installed on this system." >&2
    exit 1
fi

echo "Ensuring writable directories for www-data..."
mkdir -p "$APP_DIR/logs" "$APP_DIR/media" "$APP_DIR/staticfiles"
chown -R www-data:www-data "$APP_DIR/logs" "$APP_DIR/media" "$APP_DIR/staticfiles"

echo "Restarting exam-portal service (entrypoint.sh will run migrate, ensure_superuser, and collectstatic)..."
sudo systemctl restart exam-portal
sudo nginx -t
sudo systemctl reload nginx

echo "Deployment complete!"
