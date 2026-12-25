#!/bin/sh
# Applies the domain and the memory limit chosen on the web UI's settings page:
# puts them in .env and starts the containers again.
#
#   ./deploy/apply-settings.sh           applies what is waiting, then ends
#   ./deploy/apply-settings.sh --watch   keeps running and applies every change
#
# The helper container runs the second one; see compose.yaml. The first is for doing
# without that container.
#
# Docker gives control of the whole machine, so the web UI has no access to it. It
# can only ask this script, which takes nothing but a valid domain and memory limit.
# If the containers do not start with them, the old .env comes back.
set -eu

# In the helper container the scripts are apart from the project's folder.
scripts=$(cd "$(dirname "$0")" && pwd)
cd "${PROJECT_FOLDER:-$scripts/..}"
. "$scripts/common.sh"

say() { echo "apply-settings.sh: $*"; }

case ${1:-} in
'') action=take ;;
--watch)
    action=wait
    # Older versions ran this on the machine, from a systemd service or the crontab.
    if [ -z "${PROJECT_FOLDER:-}" ]; then
        say "only the helper container does this now. Run ./deploy/install.sh"
        exit
    fi
    ;;
*) fail "the only option is --watch" ;;
esac

need_env

ask() { docker compose exec -T proxy python -m socks4mybox.restart /data "$@" </dev/null; }

# Whether $1 as a whole matches the pattern $2.
matches() {
    [ "$(printf '%s\n' "$1" | wc -l)" -eq 1 ] && printf '%s\n' "$1" | LC_ALL=C grep -Eqx "$2"
}

# The old .env is in .env.before until the new one has proved to work, so that it is
# not lost if this script or the machine stops in between.
keep_old() {
    rm -f .env.before .env.before.new &&
        (umask 077 && cat .env >.env.before.new) && cmp -s .env .env.before.new &&
        mv .env.before.new .env.before
}

bring_back_old() {
    [ -e .env.before ] || return 0
    if write_env "$(cat .env.before)"; then
        rm -f .env.before
    else
        say "could not write .env. The old one is in .env.before" >&2
        return 1
    fi
}

# A start that was interrupted can leave containers that Compose then trips over.
clear_containers() {
    docker compose rm -sf proxy caddy >/dev/null 2>&1 || true
}

interrupted() {
    trap '' HUP INT TERM
    if [ "$action" = wait ] && [ ! -e .stopped ]; then
        # Docker or the machine stops. The helper goes on from here when it is back.
        say "interrupted"
        exit 1
    fi
    say "interrupted, so the old settings come back. Start with them: ./deploy/run.sh" >&2
    bring_back_old || true
    ask finish "$request" "This was interrupted, so the old settings are back in .env." || true
    clear_containers
    exit 1
}

# Whether another run of this script on the machine is in the middle of a change.
busy() {
    [ "$action" = take ] && [ -e .env.before ] &&
        other=$(cat .applying 2>/dev/null) && [ "$other" != $$ ] &&
        ps -p "$other" -o args= 2>/dev/null | grep -q apply-settings
}

# Start the proxy and Caddy again. Not the helper, which may be running this.
start_again() {
    start --no-build --force-recreate proxy caddy
}

# Undo what an earlier run was trying when the machine or the script was stopped.
recover() {
    ! busy || fail "another run is applying a change. Try again when it is done."
    [ -e .env.before ] || return 0
    if [ -n "$(find .env -newer .env.before)" ]; then
        # Somebody has changed it since, which counts.
        rm -f .env.before
        return
    fi
    say "the last change was interrupted, so the old settings come back"
    bring_back_old || return
    [ ! -e .stopped ] || return 0
    clear_containers
    start_again >&2 ||
        say "the old settings did not start. See: docker compose logs" >&2
}

# The domain in .env as Compose reads it: the last one, without quotes or comment.
domain_now() {
    value=$(sed -n -E 's/^[[:space:]]*(export[[:space:]]+)?UI_DOMAIN[[:space:]]*=[[:space:]]*//p' .env |
        tail -n 1 | tr -d '\r')
    case $value in
    \"*\"*) value=${value#\"} && echo "${value%%\"*}" ;;
    \'*\'*) value=${value#\'} && echo "${value%%\'*}" ;;
    *) printf '%s\n' "$value" | sed -E 's/(^|[[:space:]]+)#.*//; s/[[:space:]]+$//' ;;
    esac
}

apply() {
    request=$1
    domain=$(printf '%s\n' "$request" | sed -n 's/^UI_DOMAIN=//p')
    memory=$(printf '%s\n' "$request" | sed -n 's/^PROXY_MEMORY=//p')

    # The container is not trusted to have checked them.
    # But the domain may stay what it is, such as localhost, as nothing is written then.
    keep_domain=
    [ "$domain" != "$(domain_now)" ] || keep_domain=yes
    label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
    if [ -z "$keep_domain" ] && [ -n "$domain" ] && { [ "${#domain}" -gt 253 ] ||
        ! matches "$domain" "($label\\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])"; } ||
        ! matches "$memory" '[1-9][0-9]{2,3}' || [ "$memory" -lt 256 ] || [ "$memory" -gt 4096 ]; then
        say "refused a request that is not a valid domain and memory limit" >&2
        ask finish "$request" "The helper refused these values." || true
        return 1
    fi

    ask start "$request" || true
    say "restarting with domain ${domain:-none} and $memory MB of memory"
    if ! { { [ "$action" = wait ] || echo $$ >.applying; } && keep_old; }; then
        say "cannot save a copy of .env, so nothing changes" >&2
        ask finish "$request" "The helper could not save a copy of .env, so nothing changed." || true
        return 1
    fi
    trap interrupted HUP INT TERM
    if ! { { [ -n "$keep_domain" ] || set_value UI_DOMAIN "$domain"; } && set_value PROXY_MEMORY "$memory"; }; then
        say "cannot write .env" >&2
        bring_back_old || true
        trap - HUP INT TERM
        ask finish "$request" "The helper could not write .env." || true
        return 1
    fi
    touch .env.before # see recover
    if output=$(start_again 2>&1); then
        rm -f .env.before
        trap - HUP INT TERM
        ask finish "$request" || true
        say "done"
        return
    fi

    printf '%s\n' "$output" >&2
    say "that failed, so the old settings come back" >&2
    bring_back_old || true
    trap - HUP INT TERM
    if [ -e .stopped ]; then
        say "but the proxy stays stopped, as stop.sh was used meanwhile" >&2
        return 1
    fi
    start_again >&2 || say "the old settings did not start either. See: docker compose logs" >&2
    # Without the long ids of containers.
    reason=$(printf '%s\n' "$output" | tail -n 1 | sed 's/ *([0-9a-f]\{12,\})//g')
    ask finish "$request" "The containers did not start with these settings, so the old ones are back. Docker said: $reason" || true
    return 1
}

if [ "$action" = take ]; then
    need_docker
    ! docker compose exec -T helper docker info </dev/null >/dev/null 2>&1 ||
        fail "the helper container is running, and applies changes by itself. See: docker compose logs helper"
    recover || exit
    request=$(ask take) || fail "the proxy is not running. Start it with ./deploy/run.sh"
    [ -n "$request" ] || fail "nothing is waiting. Choose the settings in the web UI first."
    apply "$request"
    exit
fi

# When the machine starts, Docker may take longer than this.
until docker info >/dev/null 2>&1; do
    [ -n "${waiting:-}" ] || say "waiting for Docker"
    waiting=yes
    sleep 5
done

recover || true

say "waiting for changes from the web UI"
while :; do
    if request=$(ask wait 2>/dev/null); then
        up=yes
    else
        [ -z "${up:-}" ] || say "the proxy is not running"
        up=
        request=
        sleep 5
    fi
    [ -z "$request" ] || apply "$request" || sleep 1
done
