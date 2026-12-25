#!/bin/sh
# Installs the proxy and its web UI with Docker Compose, from this checkout. Run it
# again to update, or after changing .env:
#
#   ./deploy/install.sh
#
# It first gets the newest version with git pull. If that fails, it stops and leaves
# everything as it was. To install the version that is already here instead:
#
#   ./deploy/install.sh --without-pull
#
# The first run creates .env with a random UI_PASSWORD. Later runs keep .env, the
# users and the rest of the data, and rebuild and restart what has changed.
#
# In a CI job, or another script, give the settings in the environment, by their names in
# .env.example. They go into .env, and replace what is there:
#
#   UI_PASSWORD=... SOCKS_PORT=1081 ./deploy/install.sh --without-pull
#
# It asks nothing, ends with a status other than 0 if anything fails, and shows the
# password only in a terminal, not in a log.
#
# It also starts a helper container, which lets the web UI change its domain, the
# addresses, the ports and the memory limit. That container controls Docker, and so the whole machine; the web UI's
# does not. To do without the helper, now and later:
#
#   ./deploy/install.sh --without-helper
#
# To have it back, set RESTART_HELPER=1 in .env and run this again.
set -eu

cd "$(dirname "$0")/.."
. ./deploy/common.sh

helper=yes
pull=yes
for option in "$@"; do
    case $option in
    --without-helper) helper=no ;;
    --without-pull) pull=no ;;
    *) fail "the only options are --without-helper and --without-pull" ;;
    esac
done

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

# Get the newest version. Fails if there may be one that we could not get.
update() {
    if [ ! -e .git ]; then
        echo "Not looking for a newer version, because this folder is not a git checkout."
        return 0
    fi
    command -v git >/dev/null || fail "git is not installed. Install it, or use --without-pull."
    as_owner git rev-parse --git-dir >/dev/null || return 1
    if ! as_owner git rev-parse '@{upstream}' >/dev/null 2>&1; then
        echo "Not looking for a newer version, because this checkout follows no branch."
        return 0
    fi
    echo "Getting the newest version with git pull."
    as_owner git pull --ff-only
}

# Older versions ran the helper on the machine, as a systemd service or from the crontab.
remove_old_helper() {
    rm -f .helper # which ends it
    unit=socks4mybox-helper.service
    if [ "$(id -u)" = 0 ]; then
        folder=/etc/systemd/system
        systemd() { systemctl "$@"; }
    else
        folder=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
        systemd() { systemctl --user "$@"; }
    fi
    if [ -e "$folder/$unit" ]; then
        systemd disable --now "$unit" >/dev/null 2>&1 || true
        rm -f "${folder:?}/${unit:?}"
        systemd daemon-reload >/dev/null 2>&1 || true
        echo "Removed the systemd service of the old helper: $folder/$unit"
        [ "$(id -u)" = 0 ] ||
            echo "If nothing else of yours needs to run while you are logged out: loginctl disable-linger"
    fi
    mark="# socks4mybox helper"
    if command -v crontab >/dev/null && jobs=$(crontab -l 2>/dev/null); then
        case $jobs in
        *"$mark"*)
            { printf '%s\n' "$jobs" | grep -vF "$mark" || true; } | crontab - &&
                echo "Removed the old helper from your crontab."
            ;;
        esac
    fi
}

need_docker

if [ "$pull" = yes ]; then
    update || fail "could not update, so nothing has changed. Solve what git says above, or
install the version that is already here: ./deploy/install.sh --without-pull"
    # Go on with the new version of this script.
    exec ./deploy/install.sh --without-pull "$@"
fi

if [ ! -e .env ]; then
    # Only the owner may read it, because of the password.
    (umask 077 && cp .env.example .env)
    # With sudo, let the person who ran it still edit the file.
    [ -z "${SUDO_UID:-}" ] || chown "$SUDO_UID:$SUDO_GID" .env
    echo "Created .env from .env.example."
fi

take_environment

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

if [ "$helper" = no ]; then
    unset RESTART_HELPER # which would count more than .env
    set_value RESTART_HELPER 0 || fail "could not write .env"
fi

remove_old_helper
./deploy/run.sh

proxy=$(docker compose exec -T proxy sh -c \
    'echo "$SOCKS4MYBOX_SHOW_SOCKS_BIND:$SOCKS4MYBOX_SHOW_SOCKS_PORT"')
address=$(docker compose port caddy 8088 | head -n 1)
domain=$(docker compose exec -T caddy printenv UI_DOMAIN || true)

if [ -z "$(docker compose ps -q --status running helper)" ]; then
    helper_note="none. The web UI shows a command to run instead."
elif docker compose exec -T helper docker info >/dev/null 2>&1; then
    helper_note="running. It lets the web UI change what needs a restart."
else
    helper_note="cannot reach Docker. The web UI shows a command to run instead."
fi

echo
echo "The proxy is running."
echo "Proxy:    SOCKS5 at $proxy"
echo "Web UI:   http://$(printf %s "$address" | sed 's/^0\.0\.0\.0:/localhost:/')"
[ -z "$domain" ] || echo "          https://$domain"
echo "Helper:   $helper_note"
if [ "$(id -u)" = 0 ] &&
    [ -n "$(find . ! -user root ! -name .env ! -path './.git*' 2>/dev/null | head -n 1)" ]; then
    echo "Warning:  this folder does not belong to root, but root runs its scripts and"
    echo "          containers. Whoever can change its files can become root. To prevent"
    echo "          that: sudo chown -R root: '$PWD'"
fi
if [ -n "$new_password" ] && [ -t 1 ]; then
    echo "Password: $new_password (also in .env)"
elif [ -n "$new_password" ]; then
    echo "Password: new and random. It is UI_PASSWORD in .env, and not shown here because this"
    echo "          may be a log."
else
    echo "Password: unchanged. It is UI_PASSWORD in .env, or the one you last set in the web UI."
fi
case $proxy in
127.*) echo "Programs on this machine need no login, unless you chose otherwise in the web UI." ;;
*) echo "Programs need a login, unless you chose otherwise in the web UI. Add users there." ;;
esac
