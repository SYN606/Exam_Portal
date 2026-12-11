#!/bin/sh

set -e

PORT="${PORT:-8000}"

# Ask user for mode only when running interactively without ENV pre-set and outside systemd
if [ -t 0 ] && [ -z "${ENV:-}" ] && [ -z "${INVOCATION_ID:-}" ]; then
    echo "========================================"
    echo "  Exam Portal Startup"
    echo "========================================"
    echo "Select mode to run:"
    echo "  1) Development mode (dev)"
    echo "  2) Production mode (prod)"
    printf "Enter choice [1/2] (default: %s): " "${ENV:-development}"
    read -r mode_choice || true
    case "$mode_choice" in
        2|prod|production|PROD|PRODUCTION)
            ENV="production"
            ;;
        1|dev|development|DEV|DEVELOPMENT)
            ENV="development"
            ;;
        "")
            ENV="${ENV:-development}"
            ;;
        *)
            echo "Invalid selection '$mode_choice'. Please choose 1 (dev) or 2 (prod)." >&2
            exit 1
            ;;
    esac
else
    ENV="${ENV:-development}"
fi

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

# Install python3-venv on Ubuntu/Debian if missing
install_ubuntu_venv_pkg() {
    if [ -f /etc/os-release ] && grep -qiE 'ubuntu|debian' /etc/os-release; then
        echo "Detected Ubuntu/Debian. Installing python3-venv package..."
        if [ "$(id -u)" -eq 0 ]; then
            apt-get update -y && apt-get install -y python3-venv
        elif command -v sudo >/dev/null 2>&1; then
            sudo apt-get update -y && sudo apt-get install -y python3-venv
        else
            echo "Error: Root/sudo is required to install python3-venv." >&2
            exit 1
        fi
    else
        echo "Error: Python 'venv' module is not available. Please install it for your OS." >&2
        exit 1
    fi
}

setup_prod_env() {
    if [ ! -f ".env" ]; then
        echo "Error: '.env' file is required in production mode!" >&2
        echo "Copy 'example.env' to '.env' and configure SECRET_KEY, ALLOWED_HOSTS, etc." >&2
        exit 1
    fi

    # Fast path: Django is already importable (e.g. Docker container)
    if command -v python >/dev/null 2>&1 && python -c "import django" >/dev/null 2>&1; then
        return 0
    fi
    if command -v python3 >/dev/null 2>&1 && python3 -c "import django" >/dev/null 2>&1; then
        return 0
    fi

    UV_BIN="$(find_uv || true)"
    if [ -z "$UV_BIN" ]; then
        echo "Error: 'uv' is required in production mode but was not found." >&2
        echo "Install uv: curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin sh" >&2
        exit 1
    fi

    echo "Syncing production dependencies with uv ($UV_BIN)..."
    export UV_CACHE_DIR="${UV_CACHE_DIR:-/tmp/uv-cache}"
    "$UV_BIN" sync --no-dev --frozen || "$UV_BIN" sync --no-dev
    export PATH="$PWD/.venv/bin:$PATH"
}

setup_dev_env() {
    # Fast path: Django is already importable
    if command -v python >/dev/null 2>&1 && python -c "import django" >/dev/null 2>&1; then
        return 0
    fi
    if command -v python3 >/dev/null 2>&1 && python3 -c "import django" >/dev/null 2>&1; then
        return 0
    fi

    UV_BIN="$(find_uv || true)"
    if [ -n "$UV_BIN" ]; then
        echo "Using 'uv' to set up development environment..."
        export UV_CACHE_DIR="${UV_CACHE_DIR:-/tmp/uv-cache}"
        "$UV_BIN" sync --frozen || "$UV_BIN" sync
        export PATH="$PWD/.venv/bin:$PATH"
        return 0
    fi

    if command -v python3 >/dev/null 2>&1; then
        SYS_PY="$(command -v python3)"
    elif command -v python >/dev/null 2>&1; then
        SYS_PY="$(command -v python)"
    else
        echo "Error: Python is not installed on this system." >&2
        exit 1
    fi

    echo "Found system Python: $SYS_PY"

    if [ ! -x ".venv/bin/python" ]; then
        echo "Creating virtual environment at $PWD/.venv..."
        if ! "$SYS_PY" -m venv .venv 2>/dev/null; then
            rm -rf .venv
            install_ubuntu_venv_pkg
            "$SYS_PY" -m venv .venv
        fi
    fi

    export PATH="$PWD/.venv/bin:$PATH"

    if [ ! -x ".venv/bin/pip" ]; then
        "$SYS_PY" -m ensurepip --upgrade 2>/dev/null || install_ubuntu_venv_pkg
    fi

    echo "Installing dependencies from requirements.txt..."
    .venv/bin/pip install --upgrade pip
    .venv/bin/pip install -r requirements.txt
}

echo "Running in '$ENV' mode..."

if [ "$ENV" = "production" ]; then
    setup_prod_env
else
    setup_dev_env
fi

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

echo "Checking and creating migrations for 'home' and 'exam' apps..."
"$PY_BIN" manage.py makemigrations home exam --no-input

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
