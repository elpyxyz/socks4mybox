#!/bin/sh
# Gets the newest version, if there is one, builds it and starts it:
#
#   ./deploy/update.sh
#
# Or a release, which cannot be older than what is here:
#
#   ./deploy/update.sh v0.3.0
#
# The old version runs until the new one is built. The start then ends all open connections.
# If the new one cannot be built or does not start, the old one comes back. If there is
# nothing new, this still builds and starts what is here.
#
# It keeps .env and the rest of the data, and a copy of the database from before the update.
# To go back, use rollback.sh. Settings in the environment do not count here; give those to
# install.sh.
#
# It asks nothing, and ends with a status other than 0 if the update fails, also when the
# old version is back.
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
for name in $(setting_names); do
    unset "$name"
done
check_settings

# A folder that is at a release, as after git checkout v0.3.0, follows no branch. Have it
# follow main, still at that release.
follow_main() {
    as_owner git rev-parse -q --verify '@{upstream}' >/dev/null 2>&1 && return
    if as_owner git symbolic-ref -q HEAD >/dev/null; then
        echo "This folder is on a branch of your own. Go to main first: git checkout main" >&2
        return 1
    fi
    # A clone of only one release does not know main.
    commit_at refs/remotes/origin/main >/dev/null || as_owner git remote set-branches origin main || return
    as_owner git fetch -q origin || return
    for mine in HEAD $(as_owner git for-each-ref --format='%(refname)' refs/heads/main); do
        is_in "$mine" refs/remotes/origin/main || {
            echo "There are commits of your own here, which are not in origin/main." >&2
            return 1
        }
    done
    as_owner git checkout -q -B main && as_owner git branch -q -u origin/main
}

# Get the newest version, or the release that was asked for.
get_version() {
    echo "Looking for ${version:-a new version}."
    follow_main && as_owner git fetch -q --tags || return
    if [ -z "$version" ]; then
        as_owner git merge --ff-only '@{upstream}'
        return
    fi
    release=$(commit_at "refs/tags/$version") || {
        echo "There is no release $version." >&2
        return 1
    }
    is_in "$release" '@{upstream}' || {
        echo "$version is not on the branch that this folder follows." >&2
        return 1
    }
    if [ "$release" != "$(commit_at HEAD)" ] && is_in "$release" HEAD; then
        echo "What is here is newer than $version. Only rollback.sh goes back." >&2
        return 1
    fi
    as_owner git merge -q --ff-only "$release"
}

# Copy the database, and mark both versions for rollback.sh.
keep_way_back() {
    # If this update did not start before, the copy from then is the right one.
    [ "$(commit_at "$before_ref")" != "$old" ] || {
        as_owner git update-ref "$after_ref" "$new"
        return
    }
    forget_update || return
    docker compose run --rm -T --no-deps --entrypoint python "$database_service" \
        - "$database" <<'END' || return
import contextlib, os, sqlite3, sys

os.umask(0o077)
now, copy = sys.argv[1], "/data/before-update.db"
new = copy + ".new"
for path in copy, new:
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)
if os.path.exists(now):
    with contextlib.closing(sqlite3.connect(now)) as db:
        # Unlike a backup, this leaves out what was deleted, such as removed users.
        db.execute("VACUUM INTO ?", (new,))
    os.replace(new, copy)
END
    as_owner git update-ref "$after_ref" "$new" && as_owner git update-ref "$before_ref" "$old"
}

# End because of $1, while the old version still runs.
stay() {
    # Some images may be new already. The next start would use them.
    as_owner git reset -q --keep "$old" && ./deploy/build.sh >/dev/null 2>&1 ||
        echo "This folder or its images may be partly new. Run this again before a restart." >&2
    fail "$1. The reason is above. Nothing was restarted."
}

# If somebody stops this, that stops what it is doing, and the old version comes back.
trap : INT TERM
trap 'exec >/dev/null 2>&1' HUP # the terminal is gone

# Not always what is here: somebody may have pulled without starting it.
old=$(commit_at "$running_ref") || old=$(commit_at HEAD)
get_version || fail "could not update, so nothing was built or restarted. The reason is above.
If it is about files that you changed here, put them aside: git stash"
new=$(commit_at HEAD)
if [ "$new" = "$old" ]; then
    echo "There is nothing new. Making sure that this version runs."
    exec ./deploy/install.sh --without-pull
fi

./deploy/build.sh || stay "the new version could not be built"
# Without a way back, a version that does not start would leave nothing running.
keep_way_back || stay "the database could not be copied, for going back"
./deploy/install.sh --without-pull || {
    echo "update.sh: the new version did not start, so the old one comes back" >&2
    ./deploy/rollback.sh || fail "the old version did not come back. The reason is above. Solve it
and run ./deploy/rollback.sh again, or ./deploy/update.sh for the new one."
    fail "not updated. The new version did not start, and the reason is further above."
}

echo
echo "Updated from $(as_owner git rev-parse --short "$old") to $(as_owner git rev-parse --short "$new"):"
as_owner git --no-pager log --oneline --no-decorate --first-parent -n 20 "$old..$new"
echo "To go back: ./deploy/rollback.sh"
after_update
