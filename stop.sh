#!/bin/bash
echo "Stopping Cloudflare Tunnel..."
pkill -f cloudflared || true

echo "Saving and stopping all SupoClip containers..."
docker compose stop

echo "Cleaning temporary video files..."
rm -rf /tmp/supoclip_tmp/*

echo "Done! Safe to stop/close your Codespace now."
