#!/bin/sh
# Starts the proxy and its web UI with Docker Compose, from this checkout:
#
#   ./deploy/run-docker.sh
#
# The first run creates .env with a random UI_PASSWORD. Later runs keep .env, the
# users and the rest of the data, and rebuild and restart what has changed.
set -eu

cd "$(dirname "$0")/.."

fail() {
    echo "run-docker.sh: $*" >&2
    exit 1
}

command -v docker >/dev/null ||
    fail "Docker is not installed. See https://docs.docker.com/engine/install/"
docker compose version >/dev/null 2>&1 ||
    fail "Docker Compose is missing. See https://docs.docker.com/compose/install/"
docker info >/dev/null 2>&1 ||
    fail "cannot reach Docker. Start it, or run this script with sudo if your user may not use it."

if [ ! -e .env ]; then
    # Only the owner may read it, because of the password.
    (umask 077 && cp .env.example .env)
    # With sudo, let the person who ran it still edit the file.
    [ -z "${SUDO_UID:-}" ] || chown "$SUDO_UID:$SUDO_GID" .env
    echo "Created .env from .env.example."
fi

# Fill in the password only if .env has none. The last line counts, as in Compose.
new_password=
line=$(grep -E '^[[:space:]]*(export[[:space:]]+)?UI_PASSWORD[[:space:]]*=' .env | tail -n 1 || true)
case $(printf %s "$line" | tr -d '[:space:]') in
'' | UI_PASSWORD= | exportUI_PASSWORD=)
    new_password=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
    if [ -n "$line" ]; then
        text=$(sed -E "s/^([[:space:]]*(export[[:space:]]+)?UI_PASSWORD)[[:space:]]*=[[:space:]]*$/\1=$new_password/" .env)
        printf '%s\n' "$text" >.env
    else
        printf '\nUI_PASSWORD=%s\n' "$new_password" >>.env
    fi
    echo "Put a random UI_PASSWORD in .env."
    ;;
esac

# --remove-orphans stops containers that older versions had and this one does not.
docker compose up -d --build --remove-orphans --wait --wait-timeout 180 ||
    fail "the start failed. The reason is above, or in: docker compose logs"

proxy=$(docker compose exec -T proxy sh -c \
    'echo "$SOCKS4MYBOX_SHOW_SOCKS_BIND:$SOCKS4MYBOX_SHOW_SOCKS_PORT"')
address=$(docker compose port caddy 8088 | head -n 1)
domain=$(docker compose exec -T caddy printenv UI_DOMAIN || true)

echo
echo "The proxy is running."
echo "Proxy:    SOCKS5 at $proxy"
echo "Web UI:   http://$(printf %s "$address" | sed 's/^0\.0\.0\.0:/localhost:/')"
[ -z "$domain" ] || echo "          https://$domain"
if [ -n "$new_password" ]; then
    echo "Password: $new_password (also in .env)"
else
    echo "Password: unchanged. It is UI_PASSWORD in .env, or the one you last set in the web UI."
fi
case $proxy in
127.*) echo "Until there is a user in the web UI, programs on this machine need no login." ;;
*) echo "Programs need a login. Add users in the web UI." ;;
esac
