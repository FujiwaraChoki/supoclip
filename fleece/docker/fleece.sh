#!/bin/sh
# `fleece` in SupoClip's worker image: its own Node and Chrome, so nothing else in the image depends on them.
# The worker runs as root under Docker's defaults, where Chrome cannot set up its sandbox (docs/deploy.md).
: "${FLEECE_CHROME:=/opt/chrome-headless-shell/chrome-headless-shell}"
: "${FLEECE_NO_SANDBOX=1}"
export FLEECE_CHROME FLEECE_NO_SANDBOX
# Every Chrome leaves finished child processes behind for process 1 to collect, and a Python worker does not. tini
# collects them here (-s), whatever the container was started with.
exec /usr/bin/tini -s -- /opt/fleece/bin/node /opt/fleece/src/cli/main.js "$@"
