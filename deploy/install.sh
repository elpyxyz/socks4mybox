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
# It also sets up a helper on this machine, deploy/apply-settings.sh, which lets the
# web UI change its domain and the memory limit. The helper starts with the machine:
# as a systemd service, or else from your crontab. This needs no sudo. To do without
# the helper, or to remove it again:
#
#   ./deploy/install.sh --without-helper
set -eu

cd "$(dirname "$0")/.."
root=$PWD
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

unit=socks4mybox-helper.service
cron_mark="# socks4mybox helper"

if [ "$(id -u)" = 0 ]; then
    unit_folder=/etc/systemd/system
    unit_target=multi-user.target
    systemd() { systemctl "$@"; }
else
    unit_folder=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
    unit_target=default.target
    systemd() { systemctl --user "$@"; }
fi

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

# The helper writes .helper when it starts, and ends when that file is gone.
helper_runs() {
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        [ ! -e .helper ] || return 0
        sleep 1
    done
    return 1
}

# Print the crontab without the helper. Fails if there may be one we cannot read.
other_cron_jobs() {
    if all=$(crontab -l 2>&1); then
        printf '%s\n' "$all" | grep -vF "$cron_mark" || true
    else
        case $all in *"no crontab"*) ;; *) return 1 ;; esac
    fi
}

remove_helper() {
    rm -f .helper
    if [ -e "$unit_folder/$unit" ]; then
        systemd disable --now "$unit" >/dev/null 2>&1 || true
        rm -f "${unit_folder:?}/${unit:?}"
        systemd daemon-reload >/dev/null 2>&1 || true
    fi
    if command -v crontab >/dev/null && crontab -l 2>/dev/null | grep -qF "$cron_mark"; then
        if jobs=$(other_cron_jobs); then
            printf '%s\n' "$jobs" | crontab -
        fi
    fi
}

install_service() {
    command -v systemctl >/dev/null && systemd show-environment >/dev/null 2>&1 || return 1
    echo "Installing the helper as a systemd service: $unit_folder/$unit"
    mkdir -p "$unit_folder" || return 1
    cat >"$unit_folder/$unit" <<END || return 1
[Unit]
Description=Applies the domain and memory limit chosen in the SOCKS4MyBOX web UI

[Service]
${DOCKER_HOST:+Environment="DOCKER_HOST=$DOCKER_HOST"}
ExecStart="$root/deploy/apply-settings.sh" --watch
Restart=on-failure
RestartSec=10

[Install]
WantedBy=$unit_target
END
    if systemd daemon-reload && systemd enable --quiet "$unit" &&
        systemd restart "$unit" && helper_runs; then
        # Without this, a user's services only run while that user is logged in.
        [ "$(id -u)" = 0 ] || loginctl enable-linger >/dev/null 2>&1 ||
            echo "It only runs while you are logged in. To change that: sudo loginctl enable-linger $(id -un)"
        return 0
    fi
    echo "That did not work, so it is removed again."
    remove_helper
    return 1
}

install_cron_job() {
    if command -v crontab >/dev/null && jobs=$(other_cron_jobs); then
        echo "Starting the helper, now and with the machine, from your crontab."
        {
            [ -z "$jobs" ] || printf '%s\n' "$jobs"
            echo "@reboot ${DOCKER_HOST:+DOCKER_HOST='$DOCKER_HOST' }'$root/deploy/apply-settings.sh' --watch >/dev/null 2>&1 $cron_mark"
        } | crontab - || echo "The crontab could not be changed. After a reboot, run this script again."
    else
        echo "Starting the helper. After a reboot, run this script again to start it."
    fi
    nohup ./deploy/apply-settings.sh --watch >/dev/null 2>&1 </dev/null &
    helper_runs
}

install_helper() {
    remove_helper
    case $root${DOCKER_HOST:-} in
    *[!A-Za-z0-9\ /._:@+-]*)
        echo "The helper cannot be set up in a folder with special characters in its name." >&2
        return 1
        ;;
    esac
    install_service || install_cron_job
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

./deploy/build.sh
./deploy/run.sh

proxy=$(docker compose exec -T proxy sh -c \
    'echo "$SOCKS4MYBOX_SHOW_SOCKS_BIND:$SOCKS4MYBOX_SHOW_SOCKS_PORT"')
address=$(docker compose port caddy 8088 | head -n 1)
domain=$(docker compose exec -T caddy printenv UI_DOMAIN || true)

echo
if [ "$helper" = no ]; then
    remove_helper
    helper_note="not installed. The web UI shows a command to run instead."
elif install_helper; then
    helper_note="running. It lets the web UI change its domain and memory limit."
else
    helper_note="not running. The web UI shows a command to run instead."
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
    echo "          that: sudo chown -R root: '$root'"
fi
if [ -n "$new_password" ]; then
    echo "Password: $new_password (also in .env)"
else
    echo "Password: unchanged. It is UI_PASSWORD in .env, or the one you last set in the web UI."
fi
case $proxy in
127.*) echo "Until there is a user in the web UI, programs on this machine need no login." ;;
*) echo "Programs need a login. Add users in the web UI." ;;
esac
