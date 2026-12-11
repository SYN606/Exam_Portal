#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/var/www/exam-portal}"
DB_PATH="${SQLITE_PATH:-$APP_DIR/db.sqlite3}"
BACKUP_DIR="${BACKUP_DIR:-$APP_DIR/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

if [ ! -f "$DB_PATH" ]; then
    echo "Database not found at $DB_PATH; skipping backup."
    exit 0
fi

mkdir -p "$BACKUP_DIR"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
BACKUP_FILE="$BACKUP_DIR/db_${TIMESTAMP}.sqlite3"

sqlite3 "$DB_PATH" ".backup '$BACKUP_FILE'"
gzip -f "$BACKUP_FILE"

find "$BACKUP_DIR" -name "db_*.sqlite3.gz" -type f -mtime +"$RETENTION_DAYS" -delete
echo "Backup created: ${BACKUP_FILE}.gz"
