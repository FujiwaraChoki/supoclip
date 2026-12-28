#!/usr/bin/env bash
set -euo pipefail

if [[ ! -f .env ]]; then
    echo "Copy .env.example to .env, set the authentication secrets and choose your providers. See docs/setup.md." >&2
    exit 1
fi

if ! docker info >/dev/null 2>&1; then
    echo "Start Docker and try again." >&2
    exit 1
fi
if docker compose version >/dev/null 2>&1; then
    compose=(docker compose)
elif command -v docker-compose >/dev/null; then
    compose=(docker-compose)
else
    echo "Install Docker Compose and try again." >&2
    exit 1
fi

# Let Compose parse quoting and environment overrides. Never execute .env as a script.
if "${compose[@]}" config --help | grep -q -- '--environment'; then
    settings=$("${compose[@]}" config --environment)
    while IFS='=' read -r key value; do
        case "$key" in
            BACKEND_AUTH_SECRET|BETTER_AUTH_SECRET|TRANSCRIPTION_PROVIDER|ASSEMBLY_AI_API_KEY|SONIOX_API_KEY|LLM|OPENAI_API_KEY|GOOGLE_API_KEY|ANTHROPIC_API_KEY|OPENROUTER_API_KEY)
                printf -v "$key" '%s' "$value" ;;
        esac
    done <<< "$settings"
    unset settings value

    if [[ -z ${BACKEND_AUTH_SECRET:-} || -z ${BETTER_AUTH_SECRET:-} ]]; then
        echo "Set BACKEND_AUTH_SECRET and BETTER_AUTH_SECRET in .env before starting. See docs/setup.md." >&2
        exit 1
    fi

    warn_missing_key() {
        if [[ -z ${!1:-} ]]; then
            echo "Warning: $1 is missing in .env. Check the selected provider before processing." >&2
        fi
    }
    case "$(printf '%s' "${TRANSCRIPTION_PROVIDER:-assemblyai}" | tr '[:upper:]' '[:lower:]')" in
        soniox) warn_missing_key SONIOX_API_KEY ;;
        assemblyai) warn_missing_key ASSEMBLY_AI_API_KEY ;;
        whisper|youtube_captions|youtube-captions) ;;
        *) echo "Unknown transcription provider. Check TRANSCRIPTION_PROVIDER in docs/setup.md." >&2 ;;
    esac
    case "${LLM:-}" in
        openai:*|openai-responses:*) warn_missing_key OPENAI_API_KEY ;;
        google:*|google-gla:*) warn_missing_key GOOGLE_API_KEY ;;
        anthropic:*) warn_missing_key ANTHROPIC_API_KEY ;;
        openrouter:*) warn_missing_key OPENROUTER_API_KEY ;;
        ollama:?*) ;;
        *) echo "Check LLM in .env. Use provider:model, including ollama:model for local processing." >&2 ;;
    esac
fi

# Older Compose releases lack up --wait. Every default service has a health check.
wait_for_services() {
    local deadline=$((SECONDS + 300)) service container state ready
    while (( SECONDS < deadline )); do
        ready=true
        for service in postgres redis backend worker ai-worker frontend mcp; do
            container=$("${compose[@]}" ps -q "$service") || return 1
            [[ -n "$container" ]] || { echo "$service is not running." >&2; return 1; }
            state=$(docker inspect -f '{{if .State.Running}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container") || return 1
            case "$state" in
                healthy) ;;
                starting) ready=false ;;
                *) echo "$service is $state." >&2; return 1 ;;
            esac
        done
        if [[ "$ready" == true ]]; then return 0; fi
        sleep 3
    done
    echo "Timed out waiting for service health." >&2
    return 1
}

echo "Building SupoClip and waiting for service health..."
start_stack() {
    if "${compose[@]}" up --help | grep -q -- '--wait-timeout'; then
        "${compose[@]}" up -d --build --wait --wait-timeout 300
    else
        "${compose[@]}" up -d --build && wait_for_services
    fi
}

if ! start_stack; then
    echo "Startup failed. Check ${compose[*]} ps and ${compose[*]} logs." >&2
    exit 1
fi

binding=$("${compose[@]}" port frontend 3107)
echo "SupoClip is ready at http://localhost:${binding##*:}"
if api_binding=$("${compose[@]}" port backend 8000 2>/dev/null); then
    echo "API docs are at http://localhost:${api_binding##*:}/docs"
fi
echo "View logs with ${compose[*]} logs -f"
echo "Stop the stack with ${compose[*]} down"
