#!/bin/sh

set -e

ENV="${ENV:-development}"
PORT="${PORT:-8000}"

# Wait for Database (supports either POSTGRES_HOST or DATABASE_HOST)
DB_HOST="${POSTGRES_HOST:-$DATABASE_HOST}"
DB_PORT="${POSTGRES_PORT:-${DATABASE_PORT:-5432}}"

if [ -n "$DB_HOST" ]; then
    echo "Waiting for database ($DB_HOST:$DB_PORT)..."
    while ! nc -z "$DB_HOST" "$DB_PORT"; do
        sleep 0.5
    done
    echo "Database ready!"
fi

echo "Running in '$ENV' mode..."

echo "Applying database migrations..."
python manage.py migrate --no-input

echo "Checking automatic superuser configuration..."
python manage.py ensure_superuser

# Allow custom commands (e.g., docker compose run web python manage.py test)
if [ "$#" -gt 0 ]; then
    exec "$@"
fi

if [ "$ENV" = "production" ]; then
    echo "Collecting static files..."
    python manage.py collectstatic --no-input

    BIND_ADDR="${GUNICORN_BIND:-0.0.0.0:$PORT}"
    echo "Starting Gunicorn production server on $BIND_ADDR..."
    exec gunicorn examportal.wsgi:application \
        --bind "$BIND_ADDR" \
        --workers "${GUNICORN_WORKERS:-3}" \
        --timeout "${GUNICORN_TIMEOUT:-60}" \
        --access-logfile - \
        --error-logfile -
else
    echo "Starting Django development server on 0.0.0.0:$PORT..."
    exec python manage.py runserver "0.0.0.0:$PORT"
fi
