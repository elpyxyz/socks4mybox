#!/bin/sh
# Goes back to the version from before the last update.sh, and starts it. This ends all
# open connections:
#
#   ./deploy/rollback.sh
#
# It builds that version again, so it needs the internet. It goes back one update, not more.
# update.sh then gets the newest version again.
#
# .env and the rest of the data stay as they are now. Only if the update
# changed the format of the database, the copy from before the update comes back, and the
# script says so.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh
. ./deploy/project.sh

# Go back to the version before the last update, and start it. That version cannot read
# a database that the update has changed the format of. Only then the copy from before
# the update comes back, and the newer database stays next to it.
roll_back() {
    # This keeps changes of your own, or fails and does nothing if they are in the way.
    as_owner git reset -q --keep "$before_ref" || return
    as_owner git update-ref "$skip_ref" "$after_ref" || return
    # What runs stays until this is done. Docker still knows most of it.
    docker compose build || return
    # Everything, so that nothing uses the database, and nothing is unhealthy because of the
    # new version, which Compose would give up on. The volumes stay.
    stop_all || return
    docker compose run --rm -T --no-deps --entrypoint python "$database_service" \
        - "$database" "$restored_note" <<'END' || return
import contextlib, os, sqlite3, sys

os.umask(0o077)
now, note = sys.argv[1:]
old, undone = "/data/before-update.db", "/data/undone-update.db"

def open_db(path):
    return contextlib.closing(sqlite3.connect(path))

def version(db):
    return db.execute("PRAGMA user_version").fetchone()

if os.path.exists(old):
    with open_db(old) as before, open_db(now) as current:
        if version(before) != version(current):
            with contextlib.suppress(FileNotFoundError):
                os.remove(undone)
            try:
                # Unlike a backup, this leaves out what was deleted.
                current.execute("VACUUM INTO ?", (undone,))
            except sqlite3.Error:
                # Going back matters more.
                with open_db(undone) as kept:
                    current.backup(kept)
            before.backup(current)
            print("The old version cannot read the new database, so the one from before the update")
            print("is back. What changed since then is only in", undone)
            print(note)
END
    start_version
}

[ $# = 0 ] || fail "there are no options"
need_docker
need_env
command -v git >/dev/null || fail "git is not installed."

old=$(commit_at "$before_ref") && new=$(commit_at "$after_ref") ||
    fail "there is no update to undo. Only updates made with ./deploy/update.sh can be undone,
and only the last one."
# After a rollback that failed halfway, this is at the old version already.
case $(commit_at HEAD) in
"$old" | "$new") ;;
*) fail "this folder has another version than the one that update.sh installed, so going back
would undo more than that update. Nothing was changed." ;;
esac

roll_back || fail "could not go back. The reason is above. Solve it and run this again."
echo
echo "Went back from $(as_owner git rev-parse --short "$new") to $(as_owner git rev-parse --short "$old"), which is running now."
echo "To get the newest version again: ./deploy/update.sh"
