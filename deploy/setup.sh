#!/bin/sh
# Gets a fresh Linux machine ready for install.sh. Run it once, before that:
#
#   sudo ./deploy/setup.sh
#
# It installs only what is missing: git, curl, Docker with Compose, and what project.sh adds.
# A Docker that is there already stays as it is. At the end it tries whether the kernel can
# do WireGuard.
#
# It works on Debian, Ubuntu, Fedora, RHEL and systems made from them. Docker comes from
# Docker's own packages, and only if their key is the one below. Running it again is safe.
set -eu

. "$(dirname "$0")/common.sh"
. "$(dirname "$0")/project.sh"

# What has to be there, as program:package.
# shellcheck disable=SC2154 # from project.sh
programs="git:git curl:curl $more_programs"
oldest_docker=25

# The keys that Docker signs its packages with, from https://docs.docker.com/engine/install/
apt_key=9DC858229FC7DD38854AE2D88D81803C0EBFCD88
dnf_key=060A61C51B558A7F742B77AAC52FEB6B621E9F35
docker_packages="docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin"

find_system() {
    [ -r /etc/os-release ] || fail "this script is for Linux only. $by_hand"
    # shellcheck source=/dev/null
    . /etc/os-release
    if command -v apt-get >/dev/null; then
        manager=apt ip_package=iproute2 gpg_package=gnupg
    elif command -v dnf >/dev/null; then
        manager=dnf ip_package=iproute gpg_package=gnupg2
    else
        fail "this system has neither apt nor dnf. $by_hand"
    fi
}

# Install the packages $@.
install_packages() {
    echo "Installing: $*"
    if [ "$manager" = apt ]; then
        # A new server is often still installing its first updates. Wait for that.
        export DEBIAN_FRONTEND=noninteractive
        apt-get -q -o DPkg::Lock::Timeout=300 update &&
            # Without ca-certificates, curl and git can check nobody's certificate.
            apt-get -q -y -o DPkg::Lock::Timeout=300 install --no-install-recommends \
                ca-certificates "$@"
    else
        dnf -q -y install "$@"
    fi || fail "could not install these. The reason is above."
}

# Install the packages of those programs in $@ that are missing.
install_missing() {
    missing=
    for pair in "$@"; do
        command -v "${pair%%:*}" >/dev/null || missing="$missing ${pair#*:}"
    done
    # shellcheck disable=SC2086 # it is a list
    [ -z "$missing" ] || install_packages $missing
}

# Whether the Docker that is there will do. Ends if it will not: replacing it would stop
# whatever else runs in it.
has_docker() {
    command -v docker >/dev/null || return 1
    docker compose version >/dev/null 2>&1 ||
        fail "Docker is here, but without Compose. Nothing has changed. Add Compose:
https://docs.docker.com/compose/install/linux/"
    version=$(docker version -f '{{.Client.Version}}' 2>/dev/null || true)
    major=${version%%.*}
    matches "$major" '[0-9]+' && [ "$major" -ge "$oldest_docker" ] ||
        fail "Docker ${version:-(unknown version)} is here, but it has to be $oldest_docker or newer. Nothing has
changed. Update it: https://docs.docker.com/engine/install/"
}

# Download the key at $1 to $3, unless its fingerprint is not $2.
get_key() {
    curl -sS --fail --proto =https --retry 3 -o "$3.new" "$1" ||
        fail "could not download Docker's key"
    # Exactly this one: a second key in the file would be trusted as well.
    found=$(gpg --batch --show-keys --with-colons "$3.new" |
        awk -F: '$1 == "pub" { key = 1 } $1 == "fpr" && key { print $10; key = 0 }')
    if [ "$found" != "$2" ]; then
        rm -f "$3.new"
        fail "the key at $1 is not the one that Docker had when this script was written.
Docker was not installed."
    fi
    chmod 644 "$3.new"
    mv "$3.new" "$3"
}

add_docker_to_apt() {
    # Systems made from Ubuntu or Debian say which version they are made from.
    if [ -n "${UBUNTU_CODENAME:-}" ]; then
        from=ubuntu codename=$UBUNTU_CODENAME
    else
        from=debian codename=${DEBIAN_CODENAME:-${VERSION_CODENAME:-}}
    fi
    url=https://download.docker.com/linux/$from
    [ -n "$codename" ] &&
        curl -sS --fail --proto =https --retry 3 -o /dev/null "$url/dists/$codename/Release" ||
        fail "Docker has no packages for this system, or cannot be reached. $by_hand"
    install -d -m 755 /etc/apt/keyrings
    get_key "$url/gpg" "$apt_key" /etc/apt/keyrings/docker.asc
    cat >/etc/apt/sources.list.d/docker.sources <<END
Types: deb
URIs: $url
Suites: $codename
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
END
}

add_docker_to_dnf() {
    case ${ID:-} in
    fedora | rhel | centos) from=$ID ;;
    *) from=centos ;; # such as AlmaLinux and Rocky Linux
    esac
    key_file=/etc/pki/rpm-gpg/docker.asc
    get_key "https://download.docker.com/linux/$from/gpg" "$dnf_key" "$key_file"
    cat >/etc/yum.repos.d/docker-ce.repo <<END
[docker-ce-stable]
name=Docker CE Stable
baseurl=https://download.docker.com/linux/$from/\$releasever/\$basearch/stable
enabled=1
gpgcheck=1
gpgkey=file://$key_file
END
}

install_docker() {
    install_missing "gpg:$gpg_package"
    # A second entry for the same packages could contradict the first, which apt refuses.
    if grep -rqs '^[^#]*download\.docker\.com' /etc/apt/sources.list /etc/apt/sources.list.d \
        /etc/yum.repos.d; then
        echo "Docker's packages are set up on this machine already, so using them as they are."
    else
        "add_docker_to_$manager"
    fi
    # shellcheck disable=SC2086 # it is a list
    install_packages $docker_packages
}

start_docker() {
    ! docker info >/dev/null 2>&1 || return 0
    if [ -d /run/systemd/system ]; then
        systemctl enable --now docker || fail "Docker does not start. See: journalctl -u docker"
    else
        echo "There is no systemd here, so start Docker yourself."
    fi
}

# Making a connection also loads the kernel's module, if that is not there yet.
can_do_wireguard() {
    ip link add s4mb-try type wireguard && ip link delete s4mb-try
}

by_hand="Install these yourself: $(for pair in $programs; do printf '%s, ' "${pair#*:}"; done)and
Docker: https://docs.docker.com/engine/install/"

[ $# = 0 ] || fail "it takes no options"
[ "$(id -u)" = 0 ] || fail "put sudo in front."
find_system
docker_is_here=
! has_docker || docker_is_here=yes
# shellcheck disable=SC2086 # it is a list
install_missing $programs "ip:$ip_package"
[ -n "$docker_is_here" ] || install_docker
start_docker
# shellcheck disable=SC2154 # from project.sh
can_do_wireguard ||
    fail "all is installed, but this machine cannot do WireGuard. Its kernel has to be 5.6 or
newer. If the system was just updated, reboot and run this again. On a rented server that is
a container and not a machine of its own, only the provider can switch WireGuard on.
$without_wireguard"

echo
echo "This machine is ready. Next: ./deploy/install.sh"
echo "If your user may not use Docker, put sudo in front of that too."
[ -z "$setup_note" ] || echo "$setup_note"
