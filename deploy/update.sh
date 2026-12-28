#!/bin/sh
# Updates to the newest version, and goes back to the one that is running now if the new
# one does not start:
#
#   ./deploy/update.sh
#
# Or to a release, which has to be newer than what is installed:
#
#   ./deploy/update.sh v0.3.0
#
# It gets the new version with git and builds it while the old one keeps running.
# Then it keeps the old images and a copy of the database, and starts the new version,
# which ends all open connections. To go back later, use rollback.sh.
#
# It keeps .env and the rest of the data. Settings in the environment do not
# count here; give those to install.sh.
#
# It asks nothing, and ends with a status other than 0 if the update fails, also when
# the old version is back.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh
. ./deploy/project.sh

[ $# -le 1 ] || fail "give one version at most, such as v0.3.0"
version=${1:-}
[ -z "$version" ] || matches "$version" "$version_pattern" ||
    fail "$version is not a version, such as v0.3.0"
need_docker
need_env
command -v git >/dev/null || fail "git is not installed."
as_owner git rev-parse '@{upstream}' >/dev/null ||
    fail "this folder is not a git checkout that follows a branch, so there is nothing to
update from. To install the version that is here: ./deploy/install.sh --without-pull"

# They would count more than .env, also when going back.
for name in $(setting_names); do
    unset "$name"
done
check_settings

# The images by name, and those that are running, one "name image" on each line. The new
# version may have others.
names=$(docker compose config --images)
running=

# The image that container $1 runs. Docker may have deleted it when the same was built again.
# Then the new one is as good, and Compose has noted its ID on the container.
running_image() {
    image=$(docker inspect -f '{{.Image}}' "$1") || return
    docker image inspect "$image" >/dev/null 2>&1 ||
        image=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.image"}}' "$1") || return
    echo "$image"
}

for service in $(docker compose config --services); do
    container=$(docker compose ps -q --status running "$service")
    if [ -n "$container" ]; then
        running="$running$(image_of "$service") $(running_image "$container")
"
    elif ! is_optional "$service"; then
        fail "$service is not running, so there is no working version to go back to. Start it
with ./deploy/run.sh first, or update without a way back: ./deploy/install.sh"
    fi
done

# Name the images that were running $1, such as :before-update.
name_images() {
    printf %s "$running" | while read -r name image; do
        docker tag "$image" "$name$1" || exit
    done
}

forget_images() {
    for name in $names; do
        docker image rm "$name$1" >/dev/null 2>&1 || true
    done
}

# Keep what rollback.sh needs, in place of what it had from the last update.
save_version() {
    forget_update || return
    forget_images :before-update
    name_images :before-update || return
    docker compose exec -T "$database_service" python - "$database" <<'END' || return
import contextlib, os, sqlite3, sys

os.umask(0o077)
new = "/data/before-update.db.new"
with contextlib.suppress(FileNotFoundError):
    os.remove(new)
with contextlib.closing(sqlite3.connect(sys.argv[1])) as db:
    # Unlike a backup, this leaves out what was deleted, such as removed users.
    db.execute("VACUUM INTO ?", (new,))
os.replace(new, "/data/before-update.db")
END
    as_owner git update-ref "$after_ref" "$new" && as_owner git update-ref "$before_ref" "$old"
}

# Undo what this script has done so far, and end.
undo() {
    trap '' HUP INT TERM
    echo "update.sh: $1, so the old version comes back" >&2
    if [ "$step" = start ]; then
        roll_back || fail "the old version did not come back. The reason is above. Solve it and
run: ./deploy/rollback.sh"
    else
        # The old version is still running.
        as_owner git reset -q --keep "$old" && { [ "$step" = pull ] || name_images ""; } ||
            fail "could not undo the update. The old version still runs, but this folder may have
the new version."
    fi
    forget_images :running
    fail "not updated. The old version, $(as_owner git rev-parse --short HEAD), is running."
}

# Get the newest version, or the release that was asked for.
get_version() {
    if [ -z "$version" ]; then
        echo "Getting the newest version with git pull."
        as_owner git pull --ff-only
        return
    fi
    echo "Getting $version."
    as_owner git fetch -q --tags || return
    release=$(commit_at "refs/tags/$version") || {
        echo "There is no release $version." >&2
        return 1
    }
    is_in "$release" '@{upstream}' || {
        echo "$version is not on the branch that this folder follows." >&2
        return 1
    }
    if [ "$release" != "$old" ] && is_in "$release" "$old"; then
        echo "What is installed is newer than $version. Only rollback.sh goes back." >&2
        return 1
    fi
    as_owner git merge -q --ff-only "$release"
}

old=$(commit_at HEAD)
step=pull
trap 'undo "interrupted"' INT TERM
trap 'exec >/dev/null 2>&1; undo "interrupted"' HUP # the terminal is gone

get_version ||
    fail "could not update, so nothing has changed. Solve what it says above."
new=$(commit_at HEAD)
if [ "$new" = "$old" ]; then
    trap - HUP INT TERM
    echo "This version is here already. Making sure that it is what runs."
    exec ./deploy/install.sh --without-pull
fi

# Docker deletes an image that has no name, also one that is running, and the build takes
# the name away.
name_images :running || undo "the images that are running are gone. Has build.sh made new
ones since? Then use ./deploy/run.sh first"
step=build
./deploy/build.sh || undo "the new version could not be built"
save_version || undo "could not keep a copy of the old version"
step=start
./deploy/install.sh --without-pull || undo "the new version did not start"
trap - HUP INT TERM
forget_images :running

echo
echo "Updated from $(as_owner git rev-parse --short "$old") to $(as_owner git rev-parse --short "$new"):"
as_owner git --no-pager log --oneline --no-decorate --first-parent -n 20 "$old..$new"
echo "To go back: ./deploy/rollback.sh"
after_update
