#!/usr/bin/env bash
# Vynexa — start the FastAPI backend.
# Settings come from .env (loaded by backend/config.py) and config/business.json.

set -e

if [ ! -f .env ]; then
  echo "NOTE: no .env file found. Copy .env.example to .env and fill it in."
fi

exec uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
