# Linux (systemd + Nginx) Deployment Guide

This directory contains production deployment files for running **Exam Portal** on a Linux server (Ubuntu/Debian) with **Gunicorn**, **systemd**, and **Nginx**.

## Files

- `setup.sh` — Full automated first-time server setup (system packages, `uv`, `.env`, `.venv`, `systemd`, and `nginx`).
- `exam-portal.service` — `systemd` unit file for Gunicorn (binds to `/run/exam-portal/exam-portal.sock`).
- `nginx-exam-portal.conf` — Nginx reverse proxy template with HTTPS, `X-Forwarded-Proto`, static/media serving, and gzip.
- `deploy.sh` — Idempotent script to sync dependencies with `uv`, fix permissions, and restart services.

---

## Automated Setup (Recommended)

Run `setup.sh` from your cloned repository on Ubuntu/Debian:

```bash
# HTTP setup (auto-detects server IP in ALLOWED_HOSTS):
sudo bash deployment/setup.sh

# Or with a domain + automatic Let's Encrypt HTTPS:
sudo DOMAIN=exam.example.com CERTBOT_EMAIL=admin@example.com bash deployment/setup.sh
```

---

## Manual Server Setup

1. **Install system packages:**
   ```bash
   sudo apt update
   sudo apt install -y python3 python3-venv python3-pip nginx certbot python3-certbot-nginx
   ```

2. **Place the project in `/var/www/exam-portal`:**
   ```bash
   sudo mkdir -p /var/www/exam-portal/logs /var/www/exam-portal/media
   sudo chown -R $USER:www-data /var/www/exam-portal
   # Clone or copy project files into /var/www/exam-portal
   ```

3. **Create the virtual environment & install dependencies (using `uv` or `python3`):**
   ```bash
   cd /var/www/exam-portal

   # Option A: Using uv (recommended)
   uv sync --no-dev --frozen

   # Option B: Using standard Python venv + pip
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

4. **Configure `.env`:**
   ```bash
   cp example.env .env
   nano .env
   ```
   Set at minimum:
   ```env
   ENV=production
   SECRET_KEY=your-strong-random-secret-key
   ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
   ```
 
5. **Set permissions & install the `systemd` service:**
   `entrypoint.sh` automatically runs `migrate`, `ensure_superuser`, and `collectstatic` on startup:
   ```bash
   chmod +x /var/www/exam-portal/entrypoint.sh
   sudo mkdir -p /var/www/exam-portal/logs /var/www/exam-portal/media /var/www/exam-portal/staticfiles
   sudo chown -R www-data:www-data /var/www/exam-portal
   sudo cp deployment/exam-portal.service /etc/systemd/system/exam-portal.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now exam-portal
   sudo systemctl status exam-portal
   ```

6. **Configure Nginx & SSL:**
   - Replace `yourdomain.com` in `deployment/nginx-exam-portal.conf` with your actual domain.
   - Link the site and obtain a Let's Encrypt certificate:
     ```bash
     sudo cp deployment/nginx-exam-portal.conf /etc/nginx/sites-available/exam-portal
     sudo ln -s /etc/nginx/sites-available/exam-portal /etc/nginx/sites-enabled/exam-portal
     sudo certbot certonly --webroot -w /var/www/certbot -d yourdomain.com -d www.yourdomain.com
     sudo nginx -t && sudo systemctl reload nginx
     ```

7. **Subsequent Updates:**
   ```bash
   chmod +x /var/www/exam-portal/deployment/deploy.sh
   /var/www/exam-portal/deployment/deploy.sh
   ```
