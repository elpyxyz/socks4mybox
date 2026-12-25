#!/bin/sh
# Builds the images of the proxy and its web UI, without starting or restarting
# anything. Use run.sh afterwards. It needs no .env, so a CI job can use it as a check.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh

need_docker
# Compose wants a password even to build, but does not put it in the images.
[ -e .env ] || export UI_PASSWORD="${UI_PASSWORD:-not-used}"
docker compose build
