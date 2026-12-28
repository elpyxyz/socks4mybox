#!/bin/sh
# Builds and starts everything. If it is running already, this only restarts what the new
# build or a change to .env affects.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh
. ./deploy/project.sh

need_docker
need_env
check_settings
docker compose build
start_version || start_failed start
