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

# Start what is not running or has changed. --remove-orphans stops containers that
# older versions had and this one does not.
start() {
    rm -f .stopped
    docker compose up -d --remove-orphans --wait --wait-timeout 180 "$@"
}
