#!/bin/sh
# Has a real box in Docker join and report to the test control center, which is in a
# network of its own, through real WireGuard tunnels: first one that the box sets up by
# itself after it has joined another way, then the one of deploy/wireguard.sh, which is
# there before. Needs root, Docker, WireGuard and an .env; GitHub's checks run it.
set -eu

cd "$(dirname "$0")/.."
output=$(mktemp)
# AppArmor, as on Ubuntu 26.04, lets wg read keys from this folder only.
center_key=/etc/wireguard/test-center.key
inside() { ip netns exec center "$@"; }
clean_up() {
    ip netns pids center | xargs -r kill
    ./deploy/wireguard.sh --remove
    ip netns delete center
    [ -z "${server:-}" ] || kill "$server"
    rm -f "$output" "$center_key"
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
    ip netns exec center python3 -m tests.control_center "$@" >"$output" &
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
