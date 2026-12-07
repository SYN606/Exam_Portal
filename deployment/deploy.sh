#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/var/www/exam-portal"
VENV_DIR="$APP_DIR/.venv"

cd "$APP_DIR"

echo "Installing/updating Python dependencies..."
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -r requirements.txt

echo "Ensuring writable directories for www-data..."
mkdir -p "$APP_DIR/logs" "$APP_DIR/media" "$APP_DIR/staticfiles"
chown -R www-data:www-data "$APP_DIR/logs" "$APP_DIR/media" "$APP_DIR/staticfiles"

echo "Restarting exam-portal service (entrypoint.sh will run migrate, ensure_superuser, and collectstatic)..."
sudo systemctl restart exam-portal
sudo nginx -t
sudo systemctl reload nginx

echo "Deployment complete!"
