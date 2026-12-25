# What the Docker scripts in this folder share. They read it from the main folder.

PATH=$PATH:/usr/local/bin # cron leaves it out, and Docker is there on a Mac

fail() {
    echo "$(basename "$0"): $*" >&2
    exit 1
}

need_docker() {
    command -v docker >/dev/null ||
        fail "Docker is not installed. See https://docs.docker.com/engine/install/"
    docker compose version >/dev/null 2>&1 ||
        fail "Docker Compose is missing. See https://docs.docker.com/compose/install/"
    docker info >/dev/null 2>&1 ||
        fail "cannot reach Docker. Start it, or run this script with sudo if your user may not use it."
}

need_env() {
    [ -e .env ] || fail "there is no .env. Run ./deploy/install.sh first."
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
    touch .stopped
    docker compose stop helper
}

# Start everything, with the helper last, so that it does not start the others at the
# same time. --remove-orphans stops containers that older versions had and this one
# does not.
start_all() {
    find_socket
    stop_helper
    start "$@" proxy caddy || return
    docker compose up -d --remove-orphans "$@" helper ||
        echo "The helper did not start, so the web UI cannot change its domain and memory limit." >&2
}
