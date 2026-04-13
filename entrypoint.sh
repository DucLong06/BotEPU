#!/bin/sh
# Wrapper bắt exit code lifecycle để chẩn đoán SIGKILL/OOM
set -e
mkdir -p /app/data/logs
LIFE=/app/data/logs/lifecycle.log
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] START pid=$$" >> "$LIFE"
set +e
python -u -m src.main
EXIT=$?
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] EXIT code=$EXIT" >> "$LIFE"
exit $EXIT
