#!/bin/bash
# Diagnostic dump cho botepu container — chạy khi crash hoặc check sức khoẻ
set +e

CONTAINER=botepu
SEP="================================================"

echo "$SEP"
echo "Container State"
echo "$SEP"
docker inspect "$CONTAINER" --format \
'Status      = {{.State.Status}}
ExitCode    = {{.State.ExitCode}}
OOMKilled   = {{.State.OOMKilled}}
Error       = {{.State.Error}}
StartedAt   = {{.State.StartedAt}}
FinishedAt  = {{.State.FinishedAt}}
RestartCnt  = {{.RestartCount}}' 2>/dev/null || echo "(container not found)"

echo
echo "$SEP"
echo "docker logs (last 80, with timestamps)"
echo "$SEP"
docker logs "$CONTAINER" --tail 80 --timestamps 2>&1

echo
echo "$SEP"
echo "lifecycle.log (last 20)"
echo "$SEP"
docker exec "$CONTAINER" tail -20 /app/data/logs/lifecycle.log 2>/dev/null \
  || echo "(container not running — read volume directly: docker run --rm -v botepu_bot-data:/d alpine tail -20 /d/logs/lifecycle.log)"

echo
echo "$SEP"
echo "bot.log (last 60)"
echo "$SEP"
docker exec "$CONTAINER" tail -60 /app/data/logs/bot.log 2>/dev/null \
  || echo "(container not running)"

echo
echo "$SEP"
echo "Host OOM check (dmesg)"
echo "$SEP"
sudo dmesg -T 2>/dev/null | grep -iE 'oom|killed process' | tail -10 \
  || echo "(need sudo for dmesg, or no OOM events)"

echo
echo "$SEP"
echo "Memory stats (live snapshot)"
echo "$SEP"
docker stats "$CONTAINER" --no-stream 2>/dev/null \
  || echo "(container not running)"
