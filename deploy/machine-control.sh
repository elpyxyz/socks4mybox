#!/bin/sh
# Lets the control center run any command on this machine, as root. Off until you switch it on:
#
#   sudo ./deploy/machine-control.sh on box-12 <fingerprint>
#   sudo ./deploy/machine-control.sh off
#
# The page of this box in the control center shows the first one with the right values. The
# fingerprint is that of the control center's certificate authority.
#
# Whoever takes over the control center then has this machine too. See docs/control-center.md.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh

name=socks4mybox-machine
unit=/etc/systemd/system/$name.service
program=/opt/$name.py # root runs it, so it is not in this folder, which may be yours

need_root() {
    [ "$(id -u)" = 0 ] || fail "put sudo in front."
    command -v systemctl >/dev/null && [ -d /run/systemd/system ] ||
        fail "this needs systemd, which this machine does not use."
}

switch_on() {
    need_root
    need_docker
    matches "$1" 'box-[0-9]{1,15}' || fail "the first value has to be like box-12."
    matches "$2" '[0-9a-f]{64}' || fail "the second value has to be the fingerprint, 64 characters."
    for needed in python3 openssl; do
        command -v "$needed" >/dev/null || fail "$needed is not installed. Install it first."
    done
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || fail "Python 3.9 or later is needed."
    case $(openssl version) in
    "OpenSSL "[012].*) fail "OpenSSL 3 or later is needed." ;;
    esac
    # Before anything changes.
    python3 -I ./deploy/machine.py pin "$1" "$2" || fail "nothing was switched on."
    mkdir -p /opt
    install -m 644 ./deploy/machine.py "$program"
    cat >"$unit" <<END
# Made by deploy/machine-control.sh
[Unit]
Description=Run commands from the socks4mybox control center
After=docker.service

[Service]
ExecStart=$(command -v python3) -I $program
Restart=always
RestartSec=5
# It only talks to Docker and systemd. The commands run in a service of their own, with a network.
PrivateNetwork=yes
MemoryMax=256M

[Install]
WantedBy=multi-user.target
END
    systemctl daemon-reload
    systemctl enable -q "$name"
    systemctl restart "$name"
    echo "On. The control center can now run any command on this machine, as root."
    echo "What it ran:    journalctl -u $name"
    echo "To switch off:  sudo ./deploy/machine-control.sh off"
}

switch_off() {
    need_root
    [ -e "$unit" ] || {
        echo "It is off already."
        return
    }
    systemctl disable -q --now "$name"
    # A command that is still running ends too.
    systemctl stop "socks4mybox-command.service" 2>/dev/null || true
    rm -f "$unit" "$program"
    systemctl daemon-reload
    # What is left is when the last order came, so that none can come again.
    (cd "/var/lib/$name" && rm -rf results running command box.json authority.pem)
    echo "Off. The control center cannot run anything on this machine any more."
}

case $#:${1:-} in
3:on) switch_on "$2" "$3" ;;
1:off) switch_off ;;
*) fail "use the command from the page of this box in the control center, or: off" ;;
esac
