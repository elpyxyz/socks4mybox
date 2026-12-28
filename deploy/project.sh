# shellcheck shell=sh disable=SC2034 # the other scripts use what is set here
# What the scripts in this folder do differently for the proxy than for the control center,
# which has its own project.sh. Read it after common.sh.

project=socks4mybox
title="The proxy"
database_service=proxy
database=/data/socks4mybox.db
# Services that the rest works without.
optional_services="tunnel helper"
# When it looks for new releases. The control center does an hour earlier, as it has to know
# what newer boxes send.
updates_at=04:00

# For setup.sh: what the machine needs besides git, curl and Docker, as program:package, and
# what it says at the end.
more_programs="wg:wireguard-tools nft:nftables"
without_wireguard="The proxy works without it, and can report to a control center over HTTPS or SSH."
setup_note=

# For rollback.sh, if an older database comes back.
restored_note="That includes users, settings and traffic."

# Give .env what this version needs of it.
update_env() { :; }

# Set what compose.yaml insists on, for building and stopping without .env. It does not get
# into the images.
without_env() { export UI_PASSWORD="${UI_PASSWORD:-not-used}"; }

# End if the settings cannot work, while the old containers still run. The proxy would refuse
# to start with a short password. One with a $ may stand for something else, which only
# Compose knows.
check_settings() {
    password=${UI_PASSWORD:-$(value_now UI_PASSWORD)}
    case $password in
    '' | *'$'*) return ;;
    esac
    [ "${#password}" -ge 12 ] || fail "UI_PASSWORD, the web UI's password, needs at least 12
characters. Nothing was started or stopped. Make one with: openssl rand -hex 16"
}

# Tell compose.yaml where Docker's socket is, if it is not in the usual place, as with
# rootless Docker. Docker Desktop has it in the usual place for containers.
find_socket() {
    elsewhere=
    host=${DOCKER_HOST:-$(docker context inspect -f '{{.Endpoints.docker.Host}}' 2>/dev/null || true)}
    case $host in
    '' | *"/.docker/"*) ;;
    unix://*) export DOCKER_SOCKET="${host#unix://}" ;;
    *) # Docker is on another machine, and .env is here
        export RESTART_HELPER=0
        elsewhere=yes
        ;;
    esac
}

# Tell the proxy which system this machine has, for the control center. In its container it only
# sees that of the image. Nothing else needs this, so it is no failure if it does not work.
tell_system() {
    if [ -n "$elsewhere" ]; then
        : # this machine is not the one
    elif [ -r /etc/os-release ]; then
        cat /etc/os-release
    elif command -v sw_vers >/dev/null; then
        echo "ID=macos"
        echo "PRETTY_NAME='macOS $(sw_vers -productVersion)'"
    fi | docker compose exec -T proxy sh -c \
        'cat >/data/os-release.new && mv /data/os-release.new /data/os-release' || true
}

# Stop the helper. If it is just applying a change, .stopped has it undo that and not
# start anything.
stop_helper() {
    rm -f .stopped # it may be root's, from a run with sudo
    touch .stopped
    docker compose stop helper
}

# Start everything, with the helper last, so that it does not start the others at the
# same time. --remove-orphans stops containers that older versions had and this one
# does not.
# shellcheck disable=SC2120 # other scripts pass options
start_all() {
    find_socket
    stop_helper
    rm -f .stopped
    start "$@" proxy caddy || return
    tell_system
    docker compose up -d "$@" tunnel ||
        echo "The tunnel did not start, so this box cannot use WireGuard to its control center." >&2
    docker compose up -d --remove-orphans "$@" helper ||
        echo "The helper did not start, so the web UI cannot restart it with other settings." >&2
}

stop_all() {
    stop_helper && docker compose down --remove-orphans
}

# For update.sh, once the new version runs.
after_update() {
    machine=/opt/socks4mybox-machine.py
    if [ -e "$machine" ] && ! cmp -s deploy/machine.py "$machine"; then
        echo "The service that runs the control center's commands has a new version too. To install it,"
        echo "switch it on again with the command from the page of this box: ./deploy/machine-control.sh"
    fi
}

# For auto-update.sh, if it could not install release $1, or not even look for one if that is
# empty. The control center shows it in its logs; here only the journal has it.
update_failed() { :; }

# The rest is for install.sh.

# --without-helper does without the container that lets the web UI change addresses and
# ports. That container controls Docker, and so the whole machine. To have it back, set
# RESTART_HELPER=1 in .env and run install.sh again.
more_options=" --without-helper"
helper=yes

# Take option $1, or fail if there is none like that.
take_option() {
    [ "$1" = --without-helper ] && helper=no
}

# Before anything changes.
before_install() { :; }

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

# Once .env is there with the settings from the environment.
before_start() {
    new_password=
    if [ -z "$(value_now UI_PASSWORD)" ]; then
        new_password=$(random_password)
        set_value UI_PASSWORD "$new_password" || fail "could not write .env"
        echo "Put a random UI_PASSWORD in .env."
    fi

    if [ "$helper" = no ]; then
        unset RESTART_HELPER # which would count more than .env
        set_value RESTART_HELPER 0 || fail "could not write .env"
    fi
    remove_old_helper
}

# Once it runs, say how to use it.
after_start() {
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
    echo "$title is running."
    echo "Proxy:    SOCKS5 at $proxy"
    case $proxy in
    127.*) echo "          Programs on this machine need no login, unless you chose otherwise in the web UI." ;;
    *) echo "          Programs need a login, unless you chose otherwise in the web UI. Add users there." ;;
    esac
    echo "Web UI:   http://$(printf %s "$address" | sed 's/^0\.0\.0\.0:/localhost:/')"
    [ -z "$domain" ] || echo "          https://$domain"
    echo "Helper:   $helper_note"
    if [ -n "$new_password" ] && [ -t 1 ]; then
        echo "Password: $new_password (also in .env)"
    elif [ -n "$new_password" ]; then
        echo "Password: new and random. It is UI_PASSWORD in .env, and not shown here because this"
        echo "          may be a log."
    else
        echo "Password: unchanged. It is UI_PASSWORD in .env, or the one you last set in the web UI."
    fi
}
