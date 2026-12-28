#!/bin/sh
# Prints the version a nightly build gets, or nothing when the app is the same as in the last release.
# Needs the tags. "force" as the first argument prints one in any case.
set -eu
cd "$(dirname "$0")"
in_file=$(perl -ne 'print $1 and exit if /^version = "([0-9.]+)"/' Cargo.toml)
last=$(git tag --list 'desktop-v*' --sort=-version:refname | head -n 1)
if [ -z "$last" ]; then
    echo "$in_file"
    exit
fi
# Texts and tests do not end up in the app.
if [ "${1:-}" != force ] && git diff --quiet "$last" HEAD -- . ':!*.md' ':!tests' ':!next-version.sh' ':!set-version.sh'; then
    exit
fi
# One more than the last, unless Cargo.toml is already ahead: that is how 0.2.0 starts.
next=$(echo "${last#desktop-v}" | awk -F. '{ print $1 "." $2 "." $3 + 1 }')
printf '%s\n%s\n' "$in_file" "$next" | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1
