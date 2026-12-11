#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Exam Portal - Automated Ubuntu/Debian Production Setup Script
# Usage:
#   sudo bash deployment/setup.sh
#   sudo DOMAIN=exam.example.com CERTBOT_EMAIL=admin@example.com bash deployment/setup.sh
# ==============================================================================

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
    echo "Error: Please run this script with sudo: sudo bash deployment/setup.sh" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_DIR="${APP_DIR:-/var/www/exam-portal}"
DOMAIN="${DOMAIN:-}"
CERTBOT_EMAIL="${CERTBOT_EMAIL:-}"

# Interactive prompts when run directly in a terminal without env overrides
if [ -t 0 ]; then
    if [ -z "$DOMAIN" ]; then
        read -rp "Enter domain name (leave blank for IP-only HTTP): " DOMAIN
    fi
    if [ -n "$DOMAIN" ] && [ -z "$CERTBOT_EMAIL" ]; then
        read -rp "Enter email for Let's Encrypt SSL (leave blank to skip SSL): " CERTBOT_EMAIL
    fi
fi
DOMAIN="${DOMAIN:-_}"

echo "==> [1/7] Installing system packages (python3, curl, git, nginx, certbot)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y python3 python3-venv curl git nginx certbot python3-certbot-nginx sqlite3

echo "==> [2/7] Installing uv system-wide..."
if ! command -v uv >/dev/null 2>&1 && [ ! -x /usr/local/bin/uv ]; then
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
fi
UV_BIN="$(command -v uv || echo /usr/local/bin/uv)"
echo "Using uv: $UV_BIN"

echo "==> [3/7] Preparing application directory ($APP_DIR)..."
mkdir -p "$APP_DIR" "$APP_DIR/logs" "$APP_DIR/media" "$APP_DIR/staticfiles" /var/www/certbot

if [ "$REPO_DIR" != "$APP_DIR" ]; then
    echo "Copying project files from $REPO_DIR to $APP_DIR..."
    cp -a "$REPO_DIR/." "$APP_DIR/"
fi

cd "$APP_DIR"

echo "==> [4/7] Configuring .env..."
if [ ! -f "$APP_DIR/.env" ]; then
    cp "$APP_DIR/example.env" "$APP_DIR/.env"
    GENERATED_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"

    sed -i 's|^ENV=.*|ENV=production|' "$APP_DIR/.env"
    sed -i "s|^SECRET_KEY=.*|SECRET_KEY=$GENERATED_KEY|" "$APP_DIR/.env"

    if [ "$DOMAIN" != "_" ]; then
        sed -i "s|^ALLOWED_HOSTS=.*|ALLOWED_HOSTS=$DOMAIN,localhost,127.0.0.1|" "$APP_DIR/.env"
    else
        SERVER_IP="$(hostname -I | awk '{print $1}')"
        sed -i "s|^ALLOWED_HOSTS=.*|ALLOWED_HOSTS=${SERVER_IP:-localhost},localhost,127.0.0.1|" "$APP_DIR/.env"
    fi
    echo "Created $APP_DIR/.env in production mode with a generated SECRET_KEY."
else
    echo "$APP_DIR/.env already exists; keeping existing configuration."
    if [ "$DOMAIN" != "_" ]; then
        if grep -q '^ALLOWED_HOSTS=' "$APP_DIR/.env"; then
            CURRENT_HOSTS="$(grep '^ALLOWED_HOSTS=' "$APP_DIR/.env" | head -n1 | cut -d'=' -f2-)"
            if ! echo ",$CURRENT_HOSTS," | grep -q ",$DOMAIN,"; then
                NEW_HOSTS="${CURRENT_HOSTS:+$CURRENT_HOSTS,}$DOMAIN"
                sed -i "s|^ALLOWED_HOSTS=.*|ALLOWED_HOSTS=$NEW_HOSTS|" "$APP_DIR/.env"
                echo "Added '$DOMAIN' to ALLOWED_HOSTS in $APP_DIR/.env."
            fi
        else
            echo "ALLOWED_HOSTS=$DOMAIN,localhost,127.0.0.1" >> "$APP_DIR/.env"
            echo "Set ALLOWED_HOSTS=$DOMAIN,localhost,127.0.0.1 in $APP_DIR/.env."
        fi
    fi
fi

# Optional interactive superuser setup on first install
if [ -t 0 ] && ! grep -q '^DJANGO_SUPERUSER_USERNAME=' "$APP_DIR/.env"; then
    read -rp "Create initial admin superuser automatically? [y/N]: " create_admin
    if [[ "$create_admin" =~ ^[Yy]$ ]]; then
        read -rp "  Admin username [admin]: " admin_user
        admin_user="${admin_user:-admin}"
        read -rp "  Admin email: " admin_email
        read -rsp "  Admin password: " admin_pass
        echo ""
        if [ -n "$admin_email" ] && [ -n "$admin_pass" ]; then
            {
                echo ""
                echo "DJANGO_SUPERUSER_USERNAME=$admin_user"
                echo "DJANGO_SUPERUSER_EMAIL=$admin_email"
                echo "DJANGO_SUPERUSER_PASSWORD=$admin_pass"
            } >> "$APP_DIR/.env"
        fi
    fi
fi

echo "==> [5/7] Syncing Python dependencies with uv..."
UV_PROJECT_ENVIRONMENT="$APP_DIR/.venv" "$UV_BIN" sync --no-dev --frozen

echo "==> [6/7] Setting permissions & installing systemd service..."
chmod +x "$APP_DIR/entrypoint.sh" "$APP_DIR/deployment/deploy.sh" "$APP_DIR/deployment/setup.sh" "$APP_DIR/deployment/backup_db.sh"
chmod +x "$APP_DIR/.venv/bin/"* 2>/dev/null || true
chown -R www-data:www-data "$APP_DIR"
chmod 640 "$APP_DIR/.env"

if [ -n "${SUDO_USER:-}" ] && id "$SUDO_USER" >/dev/null 2>&1; then
    usermod -aG www-data "$SUDO_USER" || true
fi

cp "$APP_DIR/deployment/exam-portal.service" /etc/systemd/system/exam-portal.service
cp "$APP_DIR/deployment/exam-portal-backup.service" /etc/systemd/system/exam-portal-backup.service
cp "$APP_DIR/deployment/exam-portal-backup.timer" /etc/systemd/system/exam-portal-backup.timer
systemctl daemon-reload
systemctl enable exam-portal
systemctl restart exam-portal
systemctl enable --now exam-portal-backup.timer

echo "==> [7/7] Configuring Nginx reverse proxy..."
if [ "$DOMAIN" != "_" ]; then
    NGINX_DEFAULT_BLOCK=$(cat <<'DEFEOF'
# Reject direct IP / unknown Host header requests
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;
    return 444;
}

DEFEOF
)
else
    NGINX_DEFAULT_BLOCK=""
fi

cat > /etc/nginx/sites-available/exam-portal <<EOF
upstream exam_portal_app {
    server unix:/run/exam-portal/exam-portal.sock fail_timeout=0;
}

${NGINX_DEFAULT_BLOCK}server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    client_max_body_size 10M;

    gzip on;
    gzip_types text/plain text/css application/json application/javascript text/xml application/xml text/javascript;
    gzip_min_length 1024;

    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "DENY" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;

    location /.well-known/acme-challenge/ {
        root /var/www/certbot;
    }

    location /static/ {
        alias $APP_DIR/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, immutable";
        access_log off;
    }

    location /media/ {
        alias $APP_DIR/media/;
        expires 7d;
        access_log off;
    }

    location / {
        proxy_pass http://exam_portal_app;
        proxy_set_header Host \$http_host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_redirect off;
        proxy_read_timeout 60s;
        proxy_connect_timeout 60s;
    }
}
EOF

ln -sf /etc/nginx/sites-available/exam-portal /etc/nginx/sites-enabled/exam-portal
rm -f /etc/nginx/sites-enabled/default

nginx -t
systemctl enable --now nginx
systemctl reload nginx

if [ "$DOMAIN" != "_" ] && [ -n "$CERTBOT_EMAIL" ]; then
    echo "==> Obtaining SSL certificate via Certbot for $DOMAIN..."
    certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$CERTBOT_EMAIL" --redirect

    if ! grep -q "ssl_reject_handshake on;" /etc/nginx/sites-available/exam-portal; then
        cat >> /etc/nginx/sites-available/exam-portal <<'SSLEOF'

# Reject direct HTTPS IP / unknown SNI requests
server {
    listen 443 ssl default_server;
    listen [::]:443 ssl default_server;
    server_name _;
    ssl_reject_handshake on;
}
SSLEOF
        nginx -t && systemctl reload nginx
    fi
fi

echo ""
echo "Setup complete!"
echo "  Service status: sudo systemctl status exam-portal"
echo "  Service logs:   sudo journalctl -u exam-portal -n 50 --no-pager"
echo "  Create admin:   sudo -u www-data $APP_DIR/.venv/bin/python $APP_DIR/manage.py createsuperuser"
