# shellcheck shell=sh
# What the scripts in this folder share. The Docker ones run in the main folder.

PATH=$PATH:/usr/local/bin # cron leaves it out, and Docker is there on a Mac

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
the whole command, also before any settings: sudo UI_PORT=8089 ./deploy/install.sh"
}

need_env() {
    [ -e .env ] || fail "there is no .env. Run ./deploy/install.sh first."
    [ -r .env ] && [ -w .env ] || fail "your user may not change .env. Run this script with sudo."
}

# The value of $1 in .env as Compose reads it: the last one, without quotes or comment.
value_now() {
    value=$(sed -n -E "s/^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=[[:space:]]*//p" .env |
        tail -n 1 | tr -d '\r')
    case $value in
    \"*\"*) value=${value#\"} && echo "${value%%\"*}" ;;
    \'*\'*) value=${value#\'} && echo "${value%%\'*}" ;;
    *) printf '%s\n' "$value" | sed -E 's/(^|[[:space:]]+)#.*//; s/[[:space:]]+$//' ;;
    esac
}

# End if the web UI's password is too short. The proxy would refuse to start with it, so
# say so while the old one still runs. One with a $ may stand for something else, which
# only Compose knows.
check_password() {
    password=${UI_PASSWORD:-$(value_now UI_PASSWORD)}
    case $password in
    '' | *'$'*) return ;;
    esac
    [ "${#password}" -ge 12 ] || fail "UI_PASSWORD, the web UI's password, needs at least 12
characters. Nothing was started or stopped. Make one with: openssl rand -hex 16"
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

# Put the settings that are in the environment in .env, where the helper and later runs
# find them. Compose would otherwise use them for this run only. An empty one counts as
# not set, because that is what many CI systems make of a missing secret.
take_environment() {
    taken=
    for name in $(sed -n 's/^\([A-Z_]*\)=.*/\1/p' .env.example); do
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

# Tell compose.yaml where Docker's socket is, if it is not in the usual place, as with
# rootless Docker. Docker Desktop has it in the usual place for containers.
find_socket() {
    host=${DOCKER_HOST:-$(docker context inspect -f '{{.Endpoints.docker.Host}}' 2>/dev/null || true)}
    case $host in
    '' | *"/.docker/"*) ;;
    unix://*) export DOCKER_SOCKET="${host#unix://}" ;;
    *) export RESTART_HELPER=0 ;; # Docker is on another machine, and .env is here
    esac
}

# Start what is not running or has changed: everything, or the services given.
start() {
    rm -f .stopped
    docker compose up -d --wait --wait-timeout 180 "$@"
}

# Stop the helper. If it is just applying a change, .stopped has it undo that and not
# start anything.
stop_helper() {
    rm -f .stopped # it may be root's, from a run with sudo
    touch .stopped
    docker compose stop helper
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

# Start everything, with the helper last, so that it does not start the others at the
# same time. --remove-orphans stops containers that older versions had and this one
# does not.
# shellcheck disable=SC2120 # other scripts pass options
start_all() {
    find_socket
    stop_helper
    start "$@" proxy caddy || return
    docker compose up -d "$@" tunnel ||
        echo "The tunnel did not start, so this box cannot use WireGuard to its control center." >&2
    docker compose up -d --remove-orphans "$@" helper ||
        echo "The helper did not start, so the web UI cannot restart it with other settings." >&2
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

# Whether the proxy works without service $1.
is_optional() { [ "$1" = helper ] || [ "$1" = tunnel ]; }

forget_update() {
    as_owner git update-ref -d "$before_ref" && as_owner git update-ref -d "$after_ref"
}

# Go back to the version before the last update, and start it. That version cannot read
# a database that the update has changed the format of. Only then the copy from before
# the update comes back, and the newer database stays next to it.
roll_back() {
    # This keeps changes of your own, or fails and does nothing if they are in the way.
    as_owner git reset -q --keep "$before_ref" || return
    as_owner git update-ref "$skip_ref" "$after_ref" || return
    missing=
    for service in proxy caddy tunnel helper; do
        image=$(image_of "$service") || continue
        docker tag "$image:before-update" "$image" 2>/dev/null ||
            is_optional "$service" || missing="$missing $service"
    done
    # Somebody may have removed the old images.
    # shellcheck disable=SC2086 # it is a list
    [ -z "$missing" ] || docker compose build $missing || return
    find_socket
    # Without Caddy too: it may be unhealthy because of the new proxy, and Compose would
    # give up on it before its next check.
    stop_helper && docker compose rm -sf proxy caddy || return
    docker compose run --rm -T --no-deps --entrypoint python proxy - <<'END' || return
import contextlib, os, sqlite3

os.umask(0o077)
old, now, undone = "/data/before-update.db", "/data/socks4mybox.db", "/data/undone-update.db"

def open_db(path):
    return contextlib.closing(sqlite3.connect(path))

def version(db):
    return db.execute("PRAGMA user_version").fetchone()

if os.path.exists(old):
    with open_db(old) as before, open_db(now) as current:
        if version(before) != version(current):
            with open_db(undone) as kept:
                current.backup(kept)
                # Clear what was deleted, as update.sh does. Going back matters more.
                with contextlib.suppress(sqlite3.Error):
                    kept.execute("PRAGMA temp_store = MEMORY")
                    kept.execute("VACUUM")
            before.backup(current)
            print("The old version cannot read the new database, so the one from before the update")
            print("is back. Users, settings and traffic since then are only in", undone)
END
    start_all && forget_update
}
