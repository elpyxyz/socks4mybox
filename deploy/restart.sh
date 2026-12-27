#!/bin/sh
# Restarts everything, also with a new build or changes to .env. This ends all open
# connections.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh
. ./deploy/project.sh

need_docker
need_env
check_settings
docker compose build
start_all --force-recreate || start_failed restart
