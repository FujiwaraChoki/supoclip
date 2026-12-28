#!/bin/sh
# Writes a version into Cargo.toml and Cargo.lock: ./set-version.sh 0.1.7
set -eu
cd "$(dirname "$0")"
VERSION=$1
export VERSION
perl -0pi -e 's/^(name = "supoclip-desktop"\r?\nversion = ")[^"]+/$1$ENV{VERSION}/m or die "no version in $ARGV\n"' Cargo.toml Cargo.lock
