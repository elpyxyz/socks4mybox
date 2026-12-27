#!/bin/sh
# Goes back to the version from before the last update.sh, and starts it. This ends all
# open connections:
#
#   ./deploy/rollback.sh
#
# It uses the images kept by update.sh, so it needs no internet. It goes back one update,
# not more. update.sh then gets the newest version again.
#
# .env and the rest of the data stay as they are now. Only if the update
# changed the format of the database, the copy from before the update comes back, and the
# script says so.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh
. ./deploy/project.sh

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
