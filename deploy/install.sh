#!/bin/sh
# Installs what is in this checkout with Docker Compose. On a fresh Linux machine, it first
# installs what is missing, such as Docker. That takes root:
#
#   sudo ./deploy/install.sh
#
# If Docker is there and your user may use it, leave out sudo. Run it again after changing
# .env. To update, update.sh is better, as it can be undone.
#
# It first gets the newest version with git pull. If that fails, it stops and leaves
# everything as it was. To install the version that is already here instead:
#
#   ./deploy/install.sh --without-pull
#
# The first run creates .env. Later runs keep it, the password and the rest of the data, and
# rebuild and restart what has changed.
#
# In a CI job, or another script, give the settings in the environment, by their names in
# .env.example. They go into .env, and replace what is there:
#
#   UI_PORT=9000 ./deploy/install.sh --without-pull
#
# There it asks nothing, ends with a status other than 0 if anything fails, and shows no
# password, as somebody may read the log.
#
# A new installation also installs new releases by itself, every night. That takes root,
# systemd and a git checkout from GitHub; without them, the last lines say what to do. Whoever
# can publish a release then controls this machine. To do without, now and later:
#
#   ./deploy/install.sh --without-auto-update
#
# project.sh may add options.
set -eu

cd "$(dirname "$0")/.."
. ./deploy/common.sh
. ./deploy/project.sh
. ./deploy/packages.sh

pull=yes
auto_update=yes
for option in "$@"; do
    case $option in
    --without-pull) pull=no ;;
    --without-auto-update) auto_update=no ;;
    *) take_option "$option" ||
        fail "the only options are --without-pull --without-auto-update$more_options" ;;
    esac
done

# Get the newest version. Fails if there may be one that we could not get.
update() {
    if [ ! -e .git ]; then
        echo "Not looking for a newer version, because this folder is not a git checkout."
        return 0
    fi
    command -v git >/dev/null || fail "git is not installed. Install it, or use --without-pull."
    as_owner git rev-parse --git-dir >/dev/null || return 1
    if ! as_owner git rev-parse '@{upstream}' >/dev/null 2>&1; then
        echo "Not looking for a newer version, because this checkout follows no branch."
        return 0
    fi
    echo "Getting the newest version with git pull."
    as_owner git pull --ff-only
}

# Switch automatic updates $1, on or off, if that can be done from here. It asks for a sudo
# password on the first run only: Ctrl+C there would have update.sh undo an update.
switch_updates() {
    if [ "$(id -u)" = 0 ]; then
        output=$(./deploy/auto-update.sh "$1" 2>&1) || printf '%s\n' "$output" >&2
    elif [ -n "$new" ] && can_ask && [ -d /run/systemd/system ] && command -v sudo >/dev/null; then
        echo "Switching automatic updates $1 takes root, so sudo may ask for your own password."
        sudo ./deploy/auto-update.sh "$1" >/dev/null || true
    fi
}

# Do what AUTO_UPDATE in .env says, and say how it is now. An .env from before there was that
# setting has no such line, and then nothing changes.
set_updates() {
    wanted=$(value_now AUTO_UPDATE)
    if [ "$wanted" = 1 ] && ! updates_on; then
        switch_updates on
    elif [ "$wanted" = 0 ] && updates_on; then
        switch_updates off
    fi

    if ! updates_on; then
        echo "Updates:  by hand, with ./deploy/update.sh"
        [ "$wanted" = 0 ] ||
            echo "          To have new releases installed every night: sudo ./deploy/auto-update.sh on"
    elif [ "$wanted" = 0 ]; then
        echo "Updates:  still by itself. To switch that off: sudo ./deploy/auto-update.sh off"
    else
        echo "Updates:  by itself. It looks for a new release every night after $updates_at."
        echo "          To switch that off: sudo ./deploy/auto-update.sh off"
    fi
}

before_install

if [ "$pull" = yes ]; then
    update || fail "could not update, so nothing has changed. Solve what git says above, or
install the version that is already here: ./deploy/install.sh --without-pull"
    # Go on with the new version of this script.
    exec ./deploy/install.sh --without-pull "$@"
fi

# Not at updates: those should change nothing else on this machine.
if [ ! -e .env ] || ! command -v docker >/dev/null; then
    prepare_machine
fi
need_docker

new=
if [ ! -e .env ]; then
    new=yes
    # Only the folder's owner may read it, because of what may be in it. Nobody else may change
    # it either: it can have Docker Compose, and so root, start something else.
    as_owner sh -c 'umask 077 && cp .env.example .env'
    echo "Created .env from .env.example."
fi

need_env
check_settings
take_environment
if [ "$auto_update" = no ]; then
    set_value AUTO_UPDATE 0 || fail "could not write .env"
fi
before_start

./deploy/run.sh

after_start
[ "$(id -u)" != 0 ] || warn_of_other_owners
set_updates
