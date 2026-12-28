#!/usr/bin/env bash
# Exercise both Compose paths without touching any running containers.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
scratch=$(mktemp -d)
trap 'rm -r "$scratch"' EXIT
cd "$scratch"
export PATH="$scratch:$PATH"
echo 'touch should-not-run' > .env
cat > docker <<'MOCK'
#!/usr/bin/env bash
set -eu
case "$*" in
    info|"compose version") ;;
    "compose config --help") echo '--environment' ;;
    "compose config --environment")
        echo "BACKEND_AUTH_SECRET=${TEST_SECRET-synthetic}"
        echo "BETTER_AUTH_SECRET=synthetic"
        echo "LLM=ollama:local"
        echo "TRANSCRIPTION_PROVIDER=${TEST_PROVIDER-whisper}"
        echo "SONIOX_API_KEY=synthetic"
        ;;
    "compose up --help") echo "${TEST_WAIT---wait-timeout}" ;;
    "compose up -d --build --wait --wait-timeout 300") exit "${TEST_RESULT-0}" ;;
    "compose up -d --build") [[ -z "$TEST_WAIT" ]] ;;
    "compose ps -q "*) echo "$4" ;;
    "inspect "*)
        if [[ "$4" == worker ]]; then echo "${TEST_WORKER-healthy}"; else echo healthy; fi ;;
    "compose port frontend 3107") echo 'localhost:3107' ;;
    *) exit 2 ;;
esac
MOCK
chmod +x docker

expect_failure() {
    if "$root/start.sh" >output 2>&1 || grep -q 'is ready' output; then
        echo "Unexpected startup success" >&2
        exit 1
    fi
}

TEST_RESULT=1 expect_failure
grep -q 'Startup failed' output
TEST_SECRET='' expect_failure
grep -q 'BACKEND_AUTH_SECRET' output
TEST_WAIT='' TEST_WORKER=unhealthy expect_failure
grep -q 'worker is unhealthy' output
for provider in whisper soniox youtube_captions; do
    TEST_PROVIDER=$provider "$root/start.sh" >output 2>&1
    grep -q 'is ready at http://localhost:3107' output
    if grep -q 'Warning:' output; then exit 1; fi
done
TEST_WAIT='' "$root/start.sh" >output 2>&1
grep -q 'is ready' output
test ! -e should-not-run
