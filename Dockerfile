# Vynexa — production image.
# Build:  docker build -t vynexa .
# Run:    docker run -p 8000:8000 --env-file .env -v vynexa-data:/data vynexa
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    DATABASE_PATH=/data/vynexa.db

WORKDIR /app

# Unprivileged user that runs the app.
RUN groupadd --system --gid 10001 vynexa \
 && useradd --system --uid 10001 --gid vynexa --home-dir /app --shell /usr/sbin/nologin vynexa

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY backend ./backend
COPY config ./config
COPY frontend ./frontend
COPY scripts/send_test_notification.py ./scripts/send_test_notification.py
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Strip Windows line endings (the repo is edited on Windows), make the
# entrypoint executable, and create the data folder for the SQLite file.
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
 && chmod 755 /usr/local/bin/docker-entrypoint.sh \
 && mkdir -p /data && chown vynexa:vynexa /data \
 && command -v setpriv

# The SQLite database lives here. Mount a persistent disk/volume at /data
# so bookings and calls survive restarts and redeploys.
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '8000'), timeout=4)" || exit 1

# The entrypoint starts as root only to make a freshly mounted (root-owned)
# volume writable, then drops to the "vynexa" user before starting uvicorn.
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --workers 1 --no-server-header"]
