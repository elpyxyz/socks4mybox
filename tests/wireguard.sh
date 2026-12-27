#!/bin/sh
# Has a real box in Docker join and report to the test control center, which is in a
# network of its own, through real WireGuard tunnels: first one that the box sets up by
# itself after it has joined another way, then the one of deploy/wireguard.sh, which is
# there before. In between it runs commands on this machine, through deploy/machine-control.sh.
# Needs root, Docker, WireGuard, systemd and an .env; GitHub's checks run it.
set -eu

cd "$(dirname "$0")/.."
output=$(mktemp)
orders=$(mktemp -u)
mkfifo -m 600 "$orders"
exec 3<>"$orders" # open for the whole test, so that nothing waits for the other end
# AppArmor, as on Ubuntu 26.04, lets wg read keys from this folder only.
center_key=/etc/wireguard/test-center.key
inside() { ip netns exec center "$@"; }
clean_up() {
    ip netns pids center | xargs -r kill
    ./deploy/wireguard.sh --remove
    ./deploy/machine-control.sh off
    ip netns delete center
    [ -z "${server:-}" ] || kill "$server"
    rm -f "$output" "$orders" "$center_key"
}

ip netns add center
trap clean_up EXIT
trap 'exit 1' INT TERM
ip link add to-center type veth peer name to-box netns center
ip address add 198.51.100.1/30 dev to-center
ip link set to-center up
inside ip address add 198.51.100.2/30 dev to-box
inside ip link set to-box up

# Nothing but the four values may get into a file that root runs commands from.
if ./deploy/wireguard.sh --address "10.77.0.2
PostUp = touch /tmp/pwned" --center-address 10.77.0.1 --center-endpoint 198.51.100.2:51820 \
    --center-key "$(wg genkey | wg pubkey)" 2>/dev/null; then
    echo "wireguard.sh took a second line."
    exit 1
fi

(umask 077 && wg genkey >"$center_key")
inside ip link add wg0 type wireguard 2>/dev/null || inside wireguard-go wg0
inside wg set wg0 private-key "$center_key" listen-port 51820
inside ip address add 10.77.0.1/32 dev wg0
inside ip link set wg0 up
inside ip route add 10.77.0.0/24 dev wg0

# Start the test control center with these arguments, and have a new box join it at $1.
join() {
    [ -z "${center:-}" ] || { kill "$center" && wait "$center"; } || true
    : >"$output"
    # Not with inside, or $! would be the shell around it.
    ip netns exec center python3 -m tests.control_center "$@" >"$output" <"$orders" &
    center=$!
    for _ in $(seq 50); do
        [ -s "$output" ] && break
        sleep 0.2
    done
    sed -i '/^CONTROL_CENTER_/d; /^SOCKS_BIND=/d' .env
    cat >>.env <<END
SOCKS_BIND=0.0.0.0
CONTROL_CENTER_HOST=$1
CONTROL_CENTER_PORT=$2
CONTROL_CENTER_JOIN_CODE=$(head -n 1 "$output")
END
}

wait_for_reports() {
    docker compose up -d --wait proxy
    for _ in $(seq 60); do
        [ "$(grep -c '^box-1 ' "$output")" -ge "$1" ] && return
        sleep 0.5
    done
    docker compose logs proxy tunnel
    echo "The control center did not get report $1."
    exit 1
}

# The box joins over the internet, then moves into WireGuard by itself.
docker compose up -d tunnel
docker compose exec -T tunnel sh -c 'until [ -e /run/tunnel/public.key ]; do sleep 0.1; done'
join 198.51.100.2 8443 "$(wg pubkey <"$center_key")" 198.51.100.2:51820
wait_for_reports 1
docker compose logs proxy | grep 'from now on only through WireGuard'
# With the way it joined closed, it still reports, also after a restart of both.
inside nft 'table inet closed { chain incoming { type filter hook input priority 0;
    iifname "to-box" tcp dport 8443 drop; }; }'
docker compose rm -sf proxy tunnel
docker compose up -d tunnel
wait_for_reports 2
# Without the tunnel it reports nothing, although the way it joined is open again.
inside nft delete table inet closed
docker compose stop tunnel
docker compose rm -sf proxy
docker compose up -d --wait proxy
sleep 5
docker compose logs proxy | grep 'control center: '
if [ "$(grep -c '^box-1 ' "$output")" != 2 ]; then
    echo "The box went around WireGuard."
    exit 1
fi
docker compose start tunnel
# It has just failed to report, so by itself it would wait up to two minutes.
docker compose restart proxy
wait_for_reports 3

# The control center runs commands on this machine, once root has switched that on here.
wait_for() {
    # Longer than the minute between two reports.
    for _ in $(seq 180); do
        grep -q "$1" "$output" && return
        sleep 0.5
    done
    docker compose logs proxy | tail -n 20
    journalctl -u socks4mybox-machine -u socks4mybox-command | tail -n 40
    grep '^box-1 ' "$output" | tail -n 3
    echo "The control center did not get: $1"
    exit 1
}
order() { echo "$1" >&3; }
fingerprint=$(sed -n '1s/^s4mb2-\([0-9a-f]*\)-.*/\1/p' "$output")
if ./deploy/machine-control.sh on box-1 "$(echo "$fingerprint" | tr 0-9a-f 1-9a-f0)"; then
    echo "It took the fingerprint of another control center."
    exit 1
fi
if ./deploy/machine-control.sh on box-2 "$fingerprint"; then
    echo "It took the name of another box."
    exit 1
fi
./deploy/machine-control.sh on box-1 "$fingerprint"
wait_for '"machine": "allow"'
# systemd must not replace $HOME, and the command has a network and all rights.
order '{"action": "run_command", "command": "id -u; echo \"$HOME ${HOME}\"; ls /sys/class/net | grep to-center; exit 3"}'
wait_for '"id": 1, "error": "", "exit": 3, "output": "0\\n/root /root\\nto-center\\n", "cut": false'
# Stopping also ends what the command has started, even if that left it behind.
order '{"action": "run_command", "command": "echo begun; setsid sleep 4321 & sleep 4322"}'
until pgrep -f 'sleep 4322' >/dev/null; do sleep 0.2; done
order '{"action": "stop_command"}'
wait_for '"id": 2, "error": "It was stopped.", "exit": null, "output": "begun'
if pgrep -f 'sleep 432[12]'; then
    echo "The command left something running."
    exit 1
fi
# A command may replace the containers that brought it here.
order "$(printf '{"action": "run_command", "command": "cd %s && docker compose up -d --wait --force-recreate proxy tunnel 2>&1 && echo replaced"}' "$PWD")"
wait_for '"id": 4, "error": "", "exit": 0, "output": ".*replaced'
# If the service ends in the middle, so does the command, and the control center hears of it.
order '{"action": "run_command", "command": "sleep 4323"}'
until pgrep -f 'sleep 4323' >/dev/null; do sleep 0.2; done
systemctl kill -s KILL socks4mybox-machine
wait_for '"id": 5, "error": "The machine or its service was restarted'
if pgrep -f 'sleep 4323'; then
    echo "The command went on without the service."
    exit 1
fi
journalctl -u socks4mybox-machine | grep "order 5 runs: 'sleep 4323'"
if docker compose logs proxy | grep 4323; then
    echo "The proxy's log shows a command."
    exit 1
fi
./deploy/machine-control.sh off
if [ -e /etc/systemd/system/socks4mybox-machine.service ]; then exit 1; fi

# What comes out of the tunnel gets no further than its container.
[ "$(docker compose exec -T tunnel cat /proc/sys/net/ipv4/ip_forward)" = 0 ]

# The tunnel of deploy/wireguard.sh, which this machine has before the box joins.
box_key=$(./deploy/wireguard.sh | tail -n 1)
inside wg set wg0 peer "$box_key" allowed-ips 10.77.0.2
./deploy/wireguard.sh --address 10.77.0.2 --center-address 10.77.0.1 \
    --center-key "$(wg pubkey <"$center_key")" --center-endpoint 198.51.100.2:51820

join 10.77.0.1 8443
wait_for_reports 1
# The code is used up by now, so this only works with the key and certificate it kept.
docker compose rm -sf proxy
wait_for_reports 2
grep '^box-1 ' "$output"
wg show socks4mybox transfer

# The control center cannot open connections to the box, neither to Docker's ports nor to
# others. That they are open shows on the other network between the two.
reaches() {
    inside python3 -c 'import socket, sys
socket.create_connection((sys.argv[1], int(sys.argv[2])), 2)' "$1" "$2" 2>/dev/null
}
python3 -m http.server 8765 >/dev/null 2>&1 &
server=$!
sleep 1
for port in 1080 8765; do
    reaches 198.51.100.1 "$port" || { echo "Port $port is not open, so this tests nothing."; exit 1; }
    if reaches 10.77.0.2 "$port"; then
        echo "The control center reached port $port of the box through the tunnel."
        exit 1
    fi
done
