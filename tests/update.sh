#!/bin/sh
# Updates and rolls back real installations in Docker, with new versions that work, that
# change the database, and that do not build or start. The versions come from a copy of
# this repository. Each case has containers and ports of its own, so all run at the same
# time, next to an installation that is there already. GitHub's checks run it.
#
#   ./tests/update.sh [works | database | broken]
set -eu

cd "$(dirname "$0")/.."
folder=$(mktemp -d)
if [ $# = 0 ]; then
    trap 'rm -rf "$folder"' EXIT
    for case in works database broken; do
        ./tests/update.sh "$case" >"$folder/$case" 2>&1 &
        eval "$case=$!"
    done
    failed=
    for case in works database broken; do
        eval "wait \$$case" || failed="$failed $case"
        echo "=== $case"
        cat "$folder/$case"
    done
    [ -z "$failed" ] || echo "These failed:$failed" >&2
    [ -z "$failed" ]
    exit
fi
case $1 in
works) number=1 ;;
database) number=2 ;;
broken) number=3 ;;
*) exit 2 ;;
esac
export COMPOSE_PROJECT_NAME="socks4mybox-test-$1"
origin=$folder/origin
export GIT_AUTHOR_NAME=Test GIT_AUTHOR_EMAIL=test@example.com
export GIT_COMMITTER_NAME=Test GIT_COMMITTER_EMAIL=test@example.com

fail() {
    echo "tests/update.sh: $*" >&2
    exit 1
}

clean_up() {
    docker compose down -v --remove-orphans --rmi all
    rm -rf "$folder"
}

# Commit what is in the origin as version $1.
release() {
    echo "$1" >"$origin/socks4mybox/release"
    git -C "$origin" add -A
    git -C "$origin" commit -q -m "Version $1"
    git -C "$origin" tag "v$1.0.0"
}

# Whether version $1 is checked out, running and healthy.
expect_version() {
    [ "$(git log -1 --format=%s)" = "Version $1" ] || fail "the checkout is not at version $1"
    [ "$(docker compose exec -T proxy cat socks4mybox/release)" = "$1" ] ||
        fail "version $1 is not running"
    curl -sS --fail -o /dev/null http://127.0.0.1:1808$number/api/health
    [ -n "$(docker compose ps -q --status running helper)" ] || fail "the helper is not running"
}

expect_users() {
    users=$(docker compose exec -T proxy python -c '
import sqlite3
db = sqlite3.connect("/data/socks4mybox.db")
print(*(name for name, in db.execute("SELECT name FROM users ORDER BY name")))')
    [ "$users" = "$1" ] || fail "the users are '$users', not '$1'"
}

add_user() {
    docker compose exec -T proxy python -c '
import sys
from socks4mybox.database import Database
Database("/data/socks4mybox.db").save_user(sys.argv[1], "s3cret-s3cret")' "$1"
}

# Delete something the way older versions did, which leaves it in the file.
leave_traces() {
    docker compose exec -T proxy python -c '
import sqlite3
db = sqlite3.connect("/data/socks4mybox.db")
db.execute("PRAGMA secure_delete = OFF")
db.executemany("INSERT INTO users VALUES (?, ?)", ((f"removed-{n}", "") for n in range(500)))
db.commit()
db.execute("DELETE FROM users WHERE name LIKE ?", ("removed-%",))
db.commit()
assert b"removed-" in open("/data/socks4mybox.db", "rb").read()'
}

expect_no_traces() {
    docker compose exec -T proxy python -c '
import sys
assert b"removed-" not in open(sys.argv[1], "rb").read()' "/data/$1" ||
        fail "$1 still has what was deleted"
}

# GitHub, which has seen all tests pass.
mkdir "$folder/bin"
cat >"$folder/bin/curl" <<END
#!/bin/sh
case "\$*" in
*https://api.github.com/*) echo '{ "total_count": 1 }' ;;
*) PATH='$PATH' exec curl "\$@" ;;
esac
END
chmod +x "$folder/bin/curl"
PATH=$folder/bin:$PATH

git clone -q --no-tags . "$origin"
git -C "$origin" checkout -q -B main
release 1
git clone -q -b main "$origin" "$folder/checkout"
cd "$folder/checkout"
# auto-update.sh wants a repository on GitHub. Git goes to the copy instead.
git remote set-url origin https://github.com/test/test.git
git config "url.$origin.insteadOf" https://github.com/test/test.git
trap clean_up EXIT
trap 'exit 1' INT TERM


if ./deploy/update.sh; then fail "it updated what is not installed"; fi
SOCKS_PORT=1108$number UI_PORT=1808$number UDP_PORTS=2${number}000-2${number}001 \
    ./deploy/install.sh --without-pull
if ./deploy/rollback.sh; then fail "it went back without an update"; fi
add_user first
cp .env "$folder/env"

case $1 in
works)
    leave_traces
    # From an installation whose images are gone, and that is stopped halfway.
    docker compose build
    docker compose stop proxy
    # At a release, not on a branch.
    git checkout -q --detach
    git branch -q -D main
    release 2
    ./deploy/update.sh
    expect_version 2
    expect_no_traces before-update.db
    add_user second
    ./deploy/update.sh # to nothing newer, which must not lose the way back
    ./deploy/rollback.sh
    expect_version 1
    expect_users "first second"
    if ./deploy/rollback.sh; then fail "it went back twice"; fi

    # By itself: not what somebody went back from, nor what is not released.
    ./deploy/auto-update.sh now
    expect_version 1
    release 3
    release 4
    git -C "$origin" tag -d v4.0.0
    ./deploy/auto-update.sh now
    expect_version 3
    ./deploy/auto-update.sh now
    expect_version 3

    ./deploy/update.sh # to version 4
    ./deploy/update.sh # to nothing newer, which must not be in the way of the next update
    release 5
    ./deploy/update.sh
    expect_version 5
    ;;
database)
    sed -i 's/^VERSION = .*/VERSION = 1000/' \
        "$origin/socks4mybox/database.py"
    release 2
    ./deploy/update.sh
    expect_version 2
    add_user second
    leave_traces
    ./deploy/rollback.sh
    expect_version 1
    expect_users first
    expect_no_traces undone-update.db
    docker compose exec -T proxy python -c '
import sqlite3
db = sqlite3.connect("/data/undone-update.db")
assert db.execute("SELECT 1 FROM users WHERE name = ?", ("second",)).fetchone()'
    ;;
broken)
    echo "raise SystemExit(1)" >"$origin/socks4mybox/__main__.py"
    release 2
    if ./deploy/update.sh; then fail "it did not say that the update failed"; fi
    expect_version 1
    expect_users first

    echo "RUN false" >>"$origin/Dockerfile"
    release 3
    before=$(docker compose ps -q proxy caddy)
    if ./deploy/update.sh; then fail "it did not say that the update failed"; fi
    [ "$before" = "$(docker compose ps -q proxy caddy)" ] ||
        fail "a build that failed restarted something"
    # As the helper does for new settings: with the images that are there.
    docker compose up -d --wait --no-build --force-recreate proxy caddy
    expect_version 1

    # Once it is solved, the way back is still to what ran. Without a copy of the database
    # there would be none, so then it does not start the new version.
    git -C "$origin" checkout -q v1.0.0 -- .
    release 4
    before=$(docker compose ps -q proxy caddy)
    docker compose exec -T proxy mkdir -p /data/before-update.db.new/full
    if ./deploy/update.sh; then fail "it updated without a way back"; fi
    [ "$before" = "$(docker compose ps -q proxy caddy)" ] ||
        fail "a copy that failed restarted something"
    expect_version 1
    docker compose exec -T proxy rm -r /data/before-update.db.new
    ./deploy/update.sh
    expect_version 4
    ./deploy/rollback.sh
    expect_version 1
    ;;
esac

cmp .env "$folder/env"
echo "Everything worked."
