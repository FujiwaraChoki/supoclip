#!/usr/bin/env bash
# Run only on a fresh CI runner with the smoke Compose override.
set -euo pipefail
base=http://localhost:3107
scratch=$(mktemp -d)
trap 'rm -r "$scratch"' EXIT
touch "$scratch/cookies"
request() {
  curl --ipv4 --silent --show-error --fail --max-time 45 --cookie "$scratch/cookies" \
    --cookie-jar "$scratch/cookies" --header "Origin: $base" "$@"
}

echo "Create an account and verify the signed backend request"
request "$base/api/auth/sign-up/email" --header 'Content-Type: application/json' \
  --data "{\"name\":\"Demo\",\"email\":\"demo@example.com\",\"password\":\"$(openssl rand -hex 24)\"}" >/dev/null
request "$base/api/tasks" >/dev/null

echo "Update the checkout and verify the existing session still works"
./update.sh --rebuild
request "$base/api/tasks" >/dev/null

echo "Upload a synthetic recording"
docker compose exec -T backend ffmpeg -loglevel error \
  -f lavfi -i testsrc2=size=360x640:rate=15 -f lavfi -i sine=frequency=440 \
  -t 30 -c:v libx264 -preset ultrafast -c:a aac -movflags frag_keyframe+empty_moov \
  -f mp4 pipe:1 > "$scratch/source.mp4"
source_path=$(request "$base/api/upload" -F "video=@$scratch/source.mp4" | jq -er '.video_path')
payload=$(jq -n --arg url "$source_path" '{source: {url: $url}, include_broll: false, processing_mode: "fast"}')
task=$(request "$base/api/tasks/create" --header 'Content-Type: application/json' \
  --data "$payload" | jq -er '.task_id')

echo "Wait for the video worker to render the clip"
deadline=$((SECONDS + 300))
while true; do
  request "$base/api/tasks/$task" > "$scratch/task.json"
  status=$(jq -er '.status' "$scratch/task.json")
  case "$status" in
    completed) break ;;
    failed|error|cancelled) echo "Processing failed ($status)" >&2; exit 1 ;;
  esac
  if (( SECONDS >= deadline )); then
    echo "Timed out waiting for a completed render" >&2
    exit 1
  fi
  sleep 2
done

echo "Download the result and verify video and audio"
clip=$(jq -er '.clips[0].id' "$scratch/task.json")
request "$base/api/tasks/$task/clips/$clip/file" -o "$scratch/clip.mp4"
docker compose exec -T backend ffprobe -v error -show_streams -show_format -of json \
  -i pipe:0 < "$scratch/clip.mp4" | jq -e '
    (.format.duration | tonumber | . > 0 and . < 29) and
    any(.streams[]; .codec_type == "video" and .width > 0) and
    any(.streams[]; .codec_type == "audio")' >/dev/null
