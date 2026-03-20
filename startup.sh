#!/bin/bash
# Azure App Service startup.
# Prefer: antenv from Oryx build or pre-built zip. Fallback: install deps at startup if missing.
export PORT=${PORT:-8000}
export SKIP_HEAVY_STARTUP=1
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

# 1) Use pre-built venv when present
if [ -x "$SCRIPT_DIR/antenv/bin/python" ]; then
  exec "$SCRIPT_DIR/antenv/bin/python" -m gunicorn --bind "0.0.0.0:$PORT" --timeout 600 --workers 1 --access-logfile - --error-logfile - wsgi:server
fi

# 2) If system Python has pandas, use it (Oryx may have installed to system site-packages)
if python -c "import pandas" 2>/dev/null; then
  exec python -m gunicorn --bind "0.0.0.0:$PORT" --timeout 600 --workers 1 --access-logfile - --error-logfile - wsgi:server
fi

# 3) Fallback: create venv in a writable dir (wwwroot is read-only on Azure)
# Use /home/site/antenv so we don't write to read-only wwwroot
VENV_DIR="${HOME}/antenv"
if [ -z "$HOME" ] || [ ! -w "$HOME" ]; then
  VENV_DIR="/tmp/antenv"
fi
echo "Dependencies not found. Installing from requirements.txt into $VENV_DIR..." >&2
python -m venv "$VENV_DIR"
# shellcheck disable=SC1091
. "$VENV_DIR/bin/activate"
pip install --upgrade pip -q
pip install -r "$SCRIPT_DIR/requirements.txt" -q
cd "$SCRIPT_DIR" || exit 1
exec "$VENV_DIR/bin/python" -m gunicorn --bind "0.0.0.0:$PORT" --timeout 600 --workers 1 --access-logfile - --error-logfile - wsgi:server
