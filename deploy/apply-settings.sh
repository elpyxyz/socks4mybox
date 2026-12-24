#!/bin/sh
# Applies the domain and the memory limit chosen on the web UI's settings page:
# puts them in .env and starts the containers again.
#
#   ./deploy/apply-settings.sh           applies what is waiting, then ends
#   ./deploy/apply-settings.sh --watch   keeps running and applies every change
#
# Docker gives control of the whole machine, so the web UI has no access to it. It
# can only ask this script, which takes nothing but a valid domain and memory limit.
# If the containers do not start with them, the old .env comes back.
set -eu

cd "$(dirname "$0")/.."

say() { echo "apply-settings.sh: $*"; }
fail() {
    say "$*" >&2
    exit 1
}

case ${1:-} in
'') action=take ;;
--watch) action=wait ;;
*) fail "the only option is --watch" ;;
esac

docker info >/dev/null 2>&1 ||
    fail "cannot reach Docker. Start it, or run this script with sudo if your user may not use it."
[ -e .env ] || fail "there is no .env. Run ./deploy/run-docker.sh first."

ask() { docker compose exec -T proxy python -m socks4mybox.restart /data "$@" </dev/null; }

start() {
    docker compose up -d --force-recreate --remove-orphans --wait --wait-timeout 180 2>&1
}

# Whether $1 as a whole matches the pattern $2.
matches() {
    [ "$(printf '%s\n' "$1" | wc -l)" -eq 1 ] && printf '%s\n' "$1" | LC_ALL=C grep -Eqx "$2"
}

# Set $1 to $2 in .env, on the line where it is or on a new one.
set_value() {
    text=$(NAME=$1 VALUE=$2 awk '
        BEGIN { name = ENVIRON["NAME"]; line = name "=" ENVIRON["VALUE"] }
        $0 ~ "^[ \t]*(export[ \t]+)?" name "[ \t]*=" { if (!done++) print line; next }
        { print }
        END { if (!done) print line }' .env)
    [ -n "$text" ] || fail "cannot read .env"
    # Written in place, so that it keeps its owner and permissions.
    printf '%s\n' "$text" >.env
}

apply() {
    request=$1
    domain=$(printf '%s\n' "$request" | sed -n 's/^UI_DOMAIN=//p')
    memory=$(printf '%s\n' "$request" | sed -n 's/^PROXY_MEMORY=//p')

    # The container is not trusted to have checked them.
    label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
    if [ "${#domain}" -gt 253 ] ||
        ! { [ -z "$domain" ] || matches "$domain" "($label\\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])"; } ||
        ! matches "$memory" '[1-9][0-9]{2,3}' || [ "$memory" -lt 256 ] || [ "$memory" -gt 4096 ]; then
        say "refused a request that is not a valid domain and memory limit" >&2
        ask finish "$request" "The script on the machine refused these values." || true
        return 1
    fi

    say "restarting with domain ${domain:-none} and $memory MB of memory"
    before=$(cat .env)
    set_value UI_DOMAIN "$domain"
    set_value PROXY_MEMORY "$memory"
    if output=$(start); then
        ask finish "$request" || true
        say "done"
        return
    fi

    printf '%s\n' "$output" >&2
    say "that failed, so the old settings come back" >&2
    printf '%s\n' "$before" >.env
    start >&2 || say "the old settings did not start either. See: docker compose logs" >&2
    # Without the long ids of containers.
    reason=$(printf '%s\n' "$output" | tail -n 1 | sed 's/ *([0-9a-f]\{12,\})//g')
    ask finish "$request" "The containers did not start with these settings, so the old ones are back. Docker said: $reason" || true
    return 1
}

if [ "$action" = take ]; then
    request=$(ask take) || fail "the proxy is not running. Start it with ./deploy/run-docker.sh"
    [ -n "$request" ] || fail "nothing is waiting. Choose the settings in the web UI first."
    apply "$request"
    exit
fi

say "waiting for changes from the web UI. Press Ctrl+C to stop."
while :; do
    if ! request=$(ask wait); then
        sleep 5 # the proxy is not running
    elif [ -n "$request" ]; then
        apply "$request" || sleep 1
    fi
done
