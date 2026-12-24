#!/bin/sh
# Builds the images of the proxy and its web UI, without starting or restarting
# anything. Use run.sh afterwards.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh

need_docker
need_env
docker compose build
