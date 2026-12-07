#!/bin/sh

set -e

ENV="${ENV:-development}"
PORT="${PORT:-8000}"

# Prefer local virtualenv if present
if [ -d ".venv/bin" ]; then
    export PATH="$PWD/.venv/bin:$PATH"
fi

# Ensure a Python environment with Django is available
ensure_dependencies() {
    # Fast path: Django is already importable (e.g. Docker image or pre-populated .venv)
    if command -v python >/dev/null 2>&1 && python -c "import django" >/dev/null 2>&1; then
        return 0
    fi
    if command -v python3 >/dev/null 2>&1 && python3 -c "import django" >/dev/null 2>&1; then
        return 0
    fi

    echo "Django not found in current environment. Setting up dependencies..."

    if command -v uv >/dev/null 2>&1; then
        echo "Using 'uv' to sync dependencies into .venv..."
        uv sync --no-dev --frozen || uv sync --no-dev
        export PATH="$PWD/.venv/bin:$PATH"
    elif command -v python3 >/dev/null 2>&1 || command -v python >/dev/null 2>&1; then
        SYS_PY="$(command -v python3 || command -v python)"
        if [ ! -d ".venv/bin" ]; then
            echo "Creating virtual environment at $PWD/.venv using $SYS_PY..."
            "$SYS_PY" -m venv .venv
        fi
        export PATH="$PWD/.venv/bin:$PATH"
        echo "Installing dependencies from requirements.txt..."
        .venv/bin/pip install --upgrade pip
        .venv/bin/pip install -r requirements.txt
    else
        echo "Error: Neither 'uv', 'python3', nor 'python' is installed on this system." >&2
        exit 1
    fi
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
