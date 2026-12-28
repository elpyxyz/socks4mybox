#!/bin/sh
# Runs deploy/install.sh on a fresh system: in a container of the image $1, such as debian:13.
# Docker cannot run in there, so it ends once all that the machine needs is installed.
# Needs Docker, the internet, and a kernel with WireGuard; GitHub's checks run it.
set -eu

cd "$(dirname "$0")/.."

# Privileged, because the script tries WireGuard. The container has a network of its own.
docker run --rm --privileged -v "$PWD/deploy:/new/deploy:ro" "$1" sh -euc '
    # Run install.sh in the folder $1, and expect it to end because of $2.
    ends() {
        if "$1/deploy/install.sh" --without-pull >/tmp/log 2>&1; then echo "It went on."; exit 1; fi
        cat /tmp/log
        grep -q "$2" /tmp/log
    }

    # With another key than Docker has, it must not install Docker.
    cp -r /new /tmp/other-key
    sed -i "s/^\(apt\|dnf\)_key=./&0/" /tmp/other-key/deploy/packages.sh
    ends /tmp/other-key "is not the one that Docker had"
    if command -v docker; then echo "It installed Docker with a wrong key."; exit 1; fi

    ends /new "cannot reach Docker"
    docker compose version
    for program in git curl; do command -v "$program"; done

    ends /new "cannot reach Docker"
    if grep Installing: /tmp/log; then echo "It installed something twice."; exit 1; fi

    /new/deploy/wireguard.sh
    for program in wg nft; do command -v "$program"; done
'
