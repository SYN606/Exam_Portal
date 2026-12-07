#!/bin/sh

set -e

ENV="${ENV:-development}"
PORT="${PORT:-8000}"

# Prefer local virtualenv if present
if [ -d ".venv/bin" ]; then
    export PATH="$PWD/.venv/bin:$PATH"
fi

# Locate uv binary across standard and user-local paths
find_uv() {
    if command -v uv >/dev/null 2>&1; then
        command -v uv
        return 0
    fi
    for candidate in /usr/local/bin/uv /usr/bin/uv /snap/bin/uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [ -x "$candidate" ]; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

# Ensure a Python environment with Django is available
ensure_dependencies() {
    # Fast path: Django is already importable
    if command -v python >/dev/null 2>&1 && python -c "import django" >/dev/null 2>&1; then
        return 0
    fi
    if command -v python3 >/dev/null 2>&1 && python3 -c "import django" >/dev/null 2>&1; then
        return 0
    fi

    echo "Django not found in current environment. Syncing dependencies with uv..."

    UV_BIN="$(find_uv || true)"
    if [ -z "$UV_BIN" ]; then
        echo "Error: 'uv' not found on PATH (/usr/local/bin/uv, /usr/bin/uv, ~/.local/bin/uv)." >&2
        echo "Install uv system-wide (e.g., sudo ln -sf \$(which uv) /usr/local/bin/uv) and restart." >&2
        exit 1
    fi

    export UV_CACHE_DIR="${UV_CACHE_DIR:-/tmp/uv-cache}"
    "$UV_BIN" sync --no-dev --frozen || "$UV_BIN" sync --no-dev
    export PATH="$PWD/.venv/bin:$PATH"
}

ensure_dependencies

# Select Python binary
if command -v python >/dev/null 2>&1; then
    PY_BIN="$(command -v python)"
elif command -v python3 >/dev/null 2>&1; then
    PY_BIN="$(command -v python3)"
else
    echo "Error: No Python interpreter found." >&2
    exit 1
fi

echo "Using Python: $PY_BIN"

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
"$PY_BIN" manage.py migrate --no-input

echo "Checking automatic superuser configuration..."
"$PY_BIN" manage.py ensure_superuser

# Allow custom commands (e.g., docker compose run web python manage.py test)
if [ "$#" -gt 0 ]; then
    exec "$@"
fi

if [ "$ENV" = "production" ]; then
    echo "Collecting static files..."
    "$PY_BIN" manage.py collectstatic --no-input

    BIND_ADDR="${GUNICORN_BIND:-0.0.0.0:$PORT}"
    echo "Starting Gunicorn production server on $BIND_ADDR..."
    if command -v gunicorn >/dev/null 2>&1; then
        exec gunicorn examportal.wsgi:application \
            --bind "$BIND_ADDR" \
            --workers "${GUNICORN_WORKERS:-3}" \
            --timeout "${GUNICORN_TIMEOUT:-60}" \
            --access-logfile - \
            --error-logfile -
    else
        exec "$PY_BIN" -m gunicorn examportal.wsgi:application \
            --bind "$BIND_ADDR" \
            --workers "${GUNICORN_WORKERS:-3}" \
            --timeout "${GUNICORN_TIMEOUT:-60}" \
            --access-logfile - \
            --error-logfile -
    fi
else
    echo "Starting Django development server on 0.0.0.0:$PORT..."
    exec "$PY_BIN" manage.py runserver "0.0.0.0:$PORT"
fi
