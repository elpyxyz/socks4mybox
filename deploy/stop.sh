#!/bin/sh
# Stops everything until you use run.sh, also after a reboot. Settings, passwords, keys and
# the rest of the data are kept.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh
. ./deploy/project.sh

need_docker
need_env_or_none
stop_all
