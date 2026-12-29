#!/usr/bin/env bash
set -euo pipefail

# Ensure nginx configuration is valid before starting
cp /app/nginx/casinosolver.conf /etc/nginx/conf.d/default.conf
rm -f /etc/nginx/sites-enabled/default
nginx -t

# Start Gunicorn on localhost plain HTTP only (Nginx handles all public TLS)
python3 -m gunicorn \
  -w 4 \
  --worker-class gthread \
  --threads 4 \
  --timeout 120 \
  --graceful-timeout 30 \
  --keep-alive 5 \
  --max-requests 1000 \
  --max-requests-jitter 100 \
  -b 127.0.0.1:8000 \
  main:app &
GUNICORN_PID=$!

# Start Nginx in foreground mode (backgrounded so we can supervise both)
nginx -g "daemon off;" &
NGINX_PID=$!

cleanup() {
  kill -TERM "$NGINX_PID" "$GUNICORN_PID" 2>/dev/null || true
  wait "$NGINX_PID" "$GUNICORN_PID" 2>/dev/null || true
}
trap cleanup TERM INT

# Exit container if either Gunicorn or Nginx dies (so Docker restarts it)
wait -n "$GUNICORN_PID" "$NGINX_PID"
EXIT_CODE=$?
cleanup
exit "$EXIT_CODE"
