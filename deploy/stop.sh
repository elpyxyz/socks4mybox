#!/bin/sh
# Stops the proxy and its web UI until you use run.sh, also after a reboot. Settings,
# users, the rest of the data and HTTPS certificates are kept.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh

need_docker
need_env
stop_helper
docker compose down --remove-orphans
