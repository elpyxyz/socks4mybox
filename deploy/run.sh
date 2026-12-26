#!/bin/sh
# Builds and starts the proxy and its web UI. If they are running already, this
# only restarts what the new build or a change to .env affects.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh

need_docker
need_env
check_password
docker compose build
start_all || start_failed start
