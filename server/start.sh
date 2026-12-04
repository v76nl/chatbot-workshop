#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

docker compose up -d --build
echo "Waiting for proxy and warming up gemma4:e4b on GPU..."
API_KEY=$(grep '^HANDSON_API_KEY=' .env | cut -d= -f2-)

for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:18100/healthz >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

curl -fsS -X POST http://127.0.0.1:18100/v1/chat/completions \
  -H "Authorization: Bearer ${API_KEY}" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma4:e4b","messages":[{"role":"user","content":"hi"}],"max_tokens":5}' >/dev/null || true

echo "Waiting for Cloudflare Quick Tunnel URL..."
for i in $(seq 1 30); do
  URL=$(docker logs handson_cloudflared 2>&1 | grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' | tail -n 1 || true)
  if [ -n "$URL" ]; then
    echo "========================================="
    echo "Base URL : ${URL}/v1"
    echo "API Key  : ${API_KEY}"
    echo "Model    : gemma4:e4b"
    echo "========================================="
    exit 0
  fi
  sleep 1
done

echo "Tunnel URL not ready yet. Check: docker logs handson_cloudflared"
exit 1
