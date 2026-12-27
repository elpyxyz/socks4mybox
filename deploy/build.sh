#!/bin/sh
# Builds the images, without starting or restarting anything. Use run.sh afterwards. It
# needs no .env, so a CI job can use it as a check.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh
. ./deploy/project.sh

need_docker
need_env_or_none
docker compose build
