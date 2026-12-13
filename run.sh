#!/bin/sh
# Run the service from this folder without Docker (reads settings from .env)
cd "$(dirname "$0")"
set -a; . ./.env; set +a
export DATA_DIR=./data PYTHONWARNINGS=ignore
PY=./.venv/Scripts/python; [ -x "$PY" ] || PY=./.venv/bin/python
exec "$PY" immich_frame.py
