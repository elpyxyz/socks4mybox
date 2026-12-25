#!/bin/sh
# Restarts the proxy and its web UI, also with a new build or changes to .env. This
# ends all open connections.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh

need_docker
need_env
docker compose build
start_all --force-recreate || fail "the restart failed. The reason is above, or in: docker compose logs"
