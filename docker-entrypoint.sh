#!/bin/sh
# Hosting volumes (Railway, Render, Fly) are usually mounted owned by root.
# Run as root only long enough to make the database folder writable, then
# drop to the unprivileged "vynexa" user for the app itself.
set -e

DB_DIR="$(dirname "${DATABASE_PATH:-/data/vynexa.db}")"

if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DB_DIR"
  chown -R vynexa:vynexa "$DB_DIR"
  exec setpriv --reuid=vynexa --regid=vynexa --init-groups "$@"
fi

exec "$@"
