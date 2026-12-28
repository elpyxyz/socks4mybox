# shellcheck shell=sh disable=SC2154 # what is not set here comes from project.sh
# What the scripts in this folder share. The Docker ones run in the main folder.
#
# These files are the same in socks4mybox and socks4myboxes: build.sh, run.sh, restart.sh,
# stop.sh, install.sh, setup.sh, update.sh, rollback.sh, auto-update.sh and this one. What is
# different there is in project.sh. Change these in both, or GitHub's checks warn.

PATH=$PATH:/usr/local/bin # cron leaves it out, and Docker is there on a Mac

# Docker would otherwise put the time of the build next to each image. A build of the same
# files would then make another image and delete the one that is running, which update.sh keeps
# for going back.
export BUILDX_NO_DEFAULT_ATTESTATIONS=1

fail() {
    echo "$(basename "$0"): $*" >&2
    exit 1
}

# Whether $1 as a whole matches the pattern $2.
matches() {
    [ "$(printf '%s\n' "$1" | wc -l)" -eq 1 ] && printf '%s\n' "$1" | LC_ALL=C grep -Eqx "$2"
}

need_docker() {
    command -v docker >/dev/null ||
        fail "Docker is not installed. On Linux, this installs it: sudo ./deploy/setup.sh
Elsewhere, see https://docs.docker.com/engine/install/"
    docker compose version >/dev/null 2>&1 ||
        fail "Docker Compose is missing. See https://docs.docker.com/compose/install/"
    docker info >/dev/null 2>&1 ||
        fail "cannot reach Docker. Start it. Or, if your user may not use it, put sudo in front of
the whole command, also before any settings: sudo UI_PORT=9000 ./deploy/install.sh"
}

need_env() {
    [ -e .env ] || fail "there is no .env. Run ./deploy/install.sh first."
    [ -r .env ] && [ -w .env ] || fail "your user may not change .env. Run this script with sudo."
    update_env
}

# For what also works before there is an .env, or once it is lost.
need_env_or_none() {
    if [ -e .env ]; then need_env; else without_env; fi
}

# The value of $1 in .env as Compose reads it: the last one, without quotes or comment.
value_now() {
    value=$(sed -n -E "s/^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=[[:space:]]*//p" .env |
        tail -n 1 | tr -d '\r')
    case $value in
    \"*\"*) value=${value#\"} && echo "${value%%\"*}" ;;
    \'*\'*) value=${value#\'} && echo "${value%%\'*}" ;;
    *) printf '%s\n' "$value" | sed -E 's/[[:space:]]+#.*//; s/[[:space:]]+$//' ;;
    esac
}

# With sudo, run git as the folder's owner. Otherwise root would own the new files, and
# git refuses to work in someone else's folder.
as_owner() {
    owner=$(ls -ld . | awk '{ print $3 }')
    if [ "$(id -u)" = 0 ] && [ "$owner" != root ] && command -v sudo >/dev/null; then
        sudo -H -u "$owner" "$@"
    else
        "$@"
    fi
}

# For when root runs what is in this folder.
warn_of_other_owners() {
    [ -n "$(find . ! -user root ! -name .env ! -path './.git*' 2>/dev/null | head -n 1)" ] || return 0
    echo "Warning:  this folder does not belong to root, but root runs its scripts and"
    echo "          containers. Whoever can change its files can become root. To prevent"
    echo "          that: sudo chown -R root: '$PWD'"
}

# Write $1 to .env, in place, so that it keeps its owner and permissions.
write_env() {
    printf '%s\n' "$1" >.env && [ "$(cat .env)" = "$1" ]
}

# Set $1 to $2 in .env, on the line where it is or on a new one.
set_value() {
    text=$(NAME=$1 VALUE=$2 awk '
        BEGIN { name = ENVIRON["NAME"]; line = name "=" ENVIRON["VALUE"] }
        $0 ~ "^[ \t]*(export[ \t]+)?" name "[ \t]*=" { if (!done++) print line; next }
        { print }
        END { if (!done) print line }' .env) && [ -n "$text" ] && write_env "$text"
}

# What can be in .env.
setting_names() { sed -n 's/^\([A-Z_]*\)=.*/\1/p' .env.example; }

# Put the settings that are in the environment in .env, where later runs find them.
# Compose would otherwise use them for this run only. An empty one counts as not set,
# because that is what many CI systems make of a missing secret.
take_environment() {
    taken=
    for name in $(setting_names); do
        eval "value=\${$name:-}"
        if [ -z "$value" ]; then
            unset "$name"
            continue
        fi
        case $value in
        *"'"* | *"
"*) fail "$name cannot have a ' or a line break" ;;
        *[!A-Za-z0-9.,:/_-]*) value="'$value'" ;; # Compose changes nothing between these
        esac
        set_value "$name" "$value" || fail "could not write .env"
        taken="$taken $name"
    done
    [ -z "$taken" ] || echo "Put these from the environment in .env:$taken"
}

random_password() { od -An -N16 -tx1 /dev/urandom | tr -d ' \n'; }

# Whether somebody is there to answer.
can_ask() { [ -t 0 ] && [ -t 1 ]; }

# Start what is not running or has changed: everything, or the services given.
start() {
    docker compose up -d --wait --wait-timeout 180 "$@"
}

# End because the containers did not start. A CI job's machine may be gone before
# somebody can look at the logs, so show them there.
start_failed() {
    if [ ! -t 1 ]; then
        docker compose ps -a >&2 || true
        docker compose logs --no-color --tail 50 >&2 || true
    fi
    fail "the $1 failed. The reason is above, or in: docker compose logs"
}

# update.sh marks two commits, the versions before and after the last update, which
# rollback.sh reads. As refs, git also keeps the commits.
before_ref=refs/deploy/before-update
after_ref=refs/deploy/after-update
# The version that somebody went back from last, or that did not start. auto-update.sh
# does not install it again.
skip_ref=refs/deploy/skip

# What a release is called, such as v0.3.0 or v0.3.0-alpha.
# shellcheck disable=SC2034 # update.sh and auto-update.sh use it
version_pattern='v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?'

commit_at() { as_owner git rev-parse -q --verify "$1^{commit}"; }

# Whether version $2 has everything that version $1 has.
is_in() { as_owner git merge-base --is-ancestor "$1" "$2"; }

# The name of the image of service $1.
image_of() { docker compose config --images | grep -- "-$1\$"; }

# Whether the rest works without service $1.
is_optional() {
    case " $optional_services " in
    *" $1 "*) ;;
    *) return 1 ;;
    esac
}

forget_update() {
    as_owner git update-ref -d "$before_ref" && as_owner git update-ref -d "$after_ref"
}

# Where auto-update.sh puts the timer that runs it, and how that starts, which tells whether
# it is for this folder.
units=/etc/systemd/system
made_by="# Made by $PWD/deploy/auto-update.sh"
updates_on() { grep -qxF "$made_by" "$units/$project-update.timer" 2>/dev/null; }

# Go back to the version before the last update, and start it. That version cannot read
# a database that the update has changed the format of. Only then the copy from before
# the update comes back, and the newer database stays next to it.
roll_back() {
    # This keeps changes of your own, or fails and does nothing if they are in the way.
    as_owner git reset -q --keep "$before_ref" || return
    as_owner git update-ref "$skip_ref" "$after_ref" || return
    services=$(docker compose config --services) || return
    missing=
    for service in $services; do
        image=$(image_of "$service") || return
        docker tag "$image:before-update" "$image" 2>/dev/null ||
            is_optional "$service" || missing="$missing $service"
    done
    # Somebody may have removed the old images.
    # shellcheck disable=SC2086 # it is a list
    [ -z "$missing" ] || docker compose build $missing || return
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
    start_all && forget_update
}
