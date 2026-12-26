#!/bin/sh
# Connects this box to the control center through a WireGuard tunnel. Run it twice:
#
#   sudo ./deploy/wireguard.sh      # shows this box's public key, for the control center
#   sudo ./deploy/wireguard.sh --address 10.77.0.2 --center-address 10.77.0.1 \
#       --center-key <the control center's public key> \
#       --center-endpoint control.example.com:51820
#
# The control center gives you the four values of the second one. Then use its address in
# the tunnel as CONTROL_CENTER_HOST. Only traffic to that address goes through the tunnel,
# and only the box can open connections in it: a firewall rule drops those that the control
# center opens, in case somebody takes it over.
# To remove it: sudo ./deploy/wireguard.sh --remove
set -eu

. "$(dirname "$0")/common.sh"

name=socks4mybox
folder=/etc/wireguard
key=$folder/$name.key
config=$folder/$name.conf
# The firewall rule has a table of its own, so it gets along with other firewalls. It comes
# before Docker's rules, which would let connections to its ports through.
table="inet ${name}_tunnel"
rule="table $table { chain incoming { type filter hook prerouting priority -150; \
iifname \"%i\" ct state != { established, related } drop; }; }"

# These end up in a file that root runs commands from, so nothing else may get in.
check() {
    matches "$2" "$3" || fail "$1 cannot be “$2”"
}

has_systemd() {
    [ -d /run/systemd/system ]
}

stop() {
    if has_systemd; then
        systemctl disable --now "wg-quick@$name" 2>/dev/null || true
    elif [ -e "$config" ] && wg show "$name" >/dev/null 2>&1; then
        wg-quick down "$name"
    fi
}

address='' center_address='' center_key='' center_endpoint='' remove=
while [ $# -gt 0 ]; do
    case $1 in
    --remove)
        remove=1
        shift
        continue
        ;;
    --address | --center-address | --center-key | --center-endpoint) ;;
    *) fail "unknown option $1; see the top of this file" ;;
    esac
    [ $# -ge 2 ] || fail "$1 needs a value"
    case $1 in
    --address) address=$2 ;;
    --center-address) center_address=$2 ;;
    --center-key) center_key=$2 ;;
    --center-endpoint) center_endpoint=$2 ;;
    esac
    shift 2
done

[ "$(id -u)" = 0 ] || fail "run it with sudo"
command -v wg-quick >/dev/null ||
    fail "WireGuard is not installed. On Debian and Ubuntu: apt install wireguard-tools"
[ "$remove" ] || command -v nft >/dev/null ||
    fail "nftables is not installed. On Debian and Ubuntu: apt install nftables"

if [ "$remove" ]; then
    stop
    rm -f "$config" "$key"
    echo "Removed the tunnel and this box's key for it."
    exit
fi

umask 077
mkdir -p "$folder"
if [ ! -s "$key" ]; then
    wg genkey >"$key.new"
    mv "$key.new" "$key"
fi

if [ -z "$address$center_address$center_key$center_endpoint" ]; then
    echo "This box's public key, for the control center:"
    wg pubkey <"$key"
    exit
fi

ip='[0-9]{1,3}(\.[0-9]{1,3}){3}|[0-9a-fA-F:]*:[0-9a-fA-F:]*'
check --address "$address" "$ip"
check --center-address "$center_address" "$ip"
check --center-key "$center_key" '[A-Za-z0-9+/]{43}='
check --center-endpoint "$center_endpoint" '([A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\]):[0-9]{1,5}'
# Without a length, WireGuard takes these as single addresses.
stop
cat >"$config" <<END
# Made by deploy/wireguard.sh, which replaces it.
[Interface]
PrivateKey = $(cat "$key")
Address = $address
# In place before the tunnel is up. If it fails, there is no tunnel. It first removes what
# a crash may have left.
PreUp = nft 'table $table {}; delete table $table; $rule'
PostDown = nft delete table $table

[Peer]
PublicKey = $center_key
Endpoint = $center_endpoint
AllowedIPs = $center_address
END

if has_systemd; then
    systemctl enable --now "wg-quick@$name"
else
    wg-quick up "$name"
    echo "There is no systemd here, so run “wg-quick up $name” after each reboot."
fi
echo "The tunnel is set up. Now use $center_address as CONTROL_CENTER_HOST."
