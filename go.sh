#!/bin/bash
cd /workspaces/supoclip

# 1. Recreate /tmp folder (Codespaces wipes /tmp on restart)
mkdir -p /tmp/supoclip_tmp

# 2. Restart Cloudflare Tunnel in the background
pkill -f cloudflared || true
rm -f /tmp/cf.log
nohup /workspaces/supoclip/cloudflared tunnel --url http://localhost:3107 > /tmp/cf.log 2>&1 &

echo "Starting Cloudflare Tunnel..."
URL=""
for i in {1..15}; do
  URL=$(grep -o 'https://[a-zA-Z0-9-]*\.trycloudflare\.com' /tmp/cf.log | head -n 1)
  if [ -n "$URL" ]; then break; fi
  sleep 1
done

if [ -z "$URL" ]; then
  echo "ERROR: Could not get Cloudflare link. Check /tmp/cf.log"
  exit 1
fi

# 3. Update .env automatically so login never says "Invalid origin"
sed -i '/^BETTER_AUTH_URL=/d; /^BETTER_AUTH_TRUSTED_ORIGINS=/d; /^NEXT_PUBLIC_APP_URL=/d; /^CORS_ORIGINS=/d' .env
cat << ENVEOF >> .env
NEXT_PUBLIC_APP_URL=$URL
BETTER_AUTH_URL=$URL
BETTER_AUTH_TRUSTED_ORIGINS=$URL,https://*.trycloudflare.com,https://urban-space-eureka-xr4jwgwwqr79f9x7j-3107.app.github.dev,http://localhost:3107
CORS_ORIGINS=$URL,https://urban-space-eureka-xr4jwgwwqr79f9x7j-3107.app.github.dev,http://localhost:3107
ENVEOF

# 4. Start all 5 containers (postgres, redis, backend, worker, frontend)
docker compose up -d --no-build postgres redis backend worker frontend pot-provider
sleep 4
docker compose ps
df -h / /tmp | tail -n 2

echo ""
echo "=================================================="
echo "OPEN THIS LINK ON YOUR IPAD:"
echo "$URL"
echo "=================================================="
