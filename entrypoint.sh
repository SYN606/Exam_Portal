#!/bin/sh

set -e

ENV="${ENV:-development}"
PORT="${PORT:-8000}"

# Prefer local virtualenv if present
if [ -d ".venv/bin" ]; then
    export PATH="$PWD/.venv/bin:$PATH"
fi

# Detect Python / uv runtime
if command -v uv >/dev/null 2>&1 && [ ! -d ".venv/bin" ]; then
    run_py() { uv run python "$@"; }
    run_gunicorn() { uv run gunicorn "$@"; }
elif command -v python >/dev/null 2>&1; then
    run_py() { python "$@"; }
    run_gunicorn() {
        if command -v gunicorn >/dev/null 2>&1; then
            gunicorn "$@"
        else
            python -m gunicorn "$@"
        fi
    }
elif command -v python3 >/dev/null 2>&1; then
    run_py() { python3 "$@"; }
    run_gunicorn() {
        if command -v gunicorn >/dev/null 2>&1; then
            gunicorn "$@"
        else
            python3 -m gunicorn "$@"
        fi
    }
else
    echo "Error: Neither 'uv', 'python3', nor 'python' is installed on this system." >&2
    exit 1
fi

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
run_py manage.py migrate --no-input

echo "Checking automatic superuser configuration..."
run_py manage.py ensure_superuser

# Allow custom commands (e.g., docker compose run web python manage.py test)
if [ "$#" -gt 0 ]; then
    exec "$@"
fi

if [ "$ENV" = "production" ]; then
    echo "Collecting static files..."
    run_py manage.py collectstatic --no-input

    BIND_ADDR="${GUNICORN_BIND:-0.0.0.0:$PORT}"
    echo "Starting Gunicorn production server on $BIND_ADDR..."
    if command -v uv >/dev/null 2>&1 && [ ! -d ".venv/bin" ]; then
        exec uv run gunicorn examportal.wsgi:application \
            --bind "$BIND_ADDR" \
            --workers "${GUNICORN_WORKERS:-3}" \
            --timeout "${GUNICORN_TIMEOUT:-60}" \
            --access-logfile - \
            --error-logfile -
    elif command -v gunicorn >/dev/null 2>&1; then
        exec gunicorn examportal.wsgi:application \
            --bind "$BIND_ADDR" \
            --workers "${GUNICORN_WORKERS:-3}" \
            --timeout "${GUNICORN_TIMEOUT:-60}" \
            --access-logfile - \
            --error-logfile -
    else
        PY_BIN="$(command -v python || command -v python3)"
        exec "$PY_BIN" -m gunicorn examportal.wsgi:application \
            --bind "$BIND_ADDR" \
            --workers "${GUNICORN_WORKERS:-3}" \
            --timeout "${GUNICORN_TIMEOUT:-60}" \
            --access-logfile - \
            --error-logfile -
    fi
else
    echo "Starting Django development server on 0.0.0.0:$PORT..."
    if command -v uv >/dev/null 2>&1 && [ ! -d ".venv/bin" ]; then
        exec uv run python manage.py runserver "0.0.0.0:$PORT"
    else
        PY_BIN="$(command -v python || command -v python3)"
        exec "$PY_BIN" manage.py runserver "0.0.0.0:$PORT"
    fi
fi
