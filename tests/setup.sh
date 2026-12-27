#!/bin/sh
# Runs deploy/setup.sh on a fresh system: in a container of the image $1, such as debian:13.
# Needs Docker, the internet, and a kernel with WireGuard; GitHub's checks run it.
set -eu

cd "$(dirname "$0")/.."

# Privileged, because the script tries WireGuard. The container has a network of its own.
docker run --rm --privileged -v "$PWD/deploy:/deploy:ro" "$1" sh -euc '
    # With another key than Docker has, it must not install Docker.
    cp -r /deploy /tmp/other-key
    sed -i "s/^\(apt\|dnf\)_key=./&0/" /tmp/other-key/setup.sh
    if /tmp/other-key/setup.sh >/tmp/log 2>&1; then echo "It took a wrong key."; exit 1; fi
    grep "is not the one that Docker had" /tmp/log || { cat /tmp/log; exit 1; }
    if command -v docker; then echo "It installed Docker with a wrong key."; exit 1; fi

    /deploy/setup.sh
    docker compose version
    for program in git curl wg nft; do command -v "$program"; done

    /deploy/setup.sh >/tmp/log
    if grep Installing: /tmp/log; then echo "It installed something twice."; exit 1; fi
'
