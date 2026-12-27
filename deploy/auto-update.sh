#!/bin/sh
# Installs new releases by itself, every night. install.sh switches it on for new
# installations, unless AUTO_UPDATE=0 is in .env. These change that setting too:
#
#   sudo ./deploy/auto-update.sh on
#   sudo ./deploy/auto-update.sh off
#
# To look for a new release once, now:
#
#   ./deploy/auto-update.sh now
#
# A release is a tag such as v0.3.0 on GitHub. It is installed only if it is on the main
# branch and all tests passed there. update.sh does the rest, and goes back if the new
# version does not start. That version, or one that you left with rollback.sh, is not
# tried again; the next release is.
#
# This machine asks GitHub. Nothing connects to this machine, and GitHub has no key to it.
set -eu
cd "$(dirname "$0")/.."
. ./deploy/common.sh
. ./deploy/project.sh

unit=$project-update

need_programs() {
    for program in git curl; do
        command -v "$program" >/dev/null || fail "$program is not installed."
    done
}

# The repository on GitHub, as owner/name.
repository() {
    as_owner git config remote.origin.url | sed -n -E \
        's#^(https://([^/@]*@)?|ssh://git@|git@)github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)$#\3#p' |
        sed 's/\.git$//'
}

need_checkout() {
    from=$(repository)
    [ -n "$from" ] && as_owner git rev-parse '@{upstream}' >/dev/null 2>&1 ||
        fail "this folder is not a git checkout that follows a branch on GitHub."
}

# The newest release on the branch that this folder follows. v0.3.0 is newer than v0.3.0-beta.
newest_release() {
    as_owner git -c versionsort.suffix=- tag --list --merged '@{upstream}' --sort=-v:refname |
        LC_ALL=C grep -Ex "$version_pattern" | head -n 1
}

# Whether GitHub has run all tests on commit $1 of the main branch, and they passed.
tests_passed() {
    runs=$(curl -sS --fail --proto =https --max-time 30 --retry 3 \
        "https://api.github.com/repos/$from/actions/workflows/tests.yml/runs?head_sha=$1&branch=main&event=push&status=success&per_page=1") ||
        fail "could not ask GitHub about the tests, so nothing has changed."
    printf '%s\n' "$runs" | grep -Eq '"total_count": *[1-9]'
}

update_now() {
    need_docker
    need_env
    need_programs
    need_checkout
    as_owner git fetch -q --tags || fail "could not look for a new release. Git says why above."
    release=$(newest_release)
    if [ -z "$release" ]; then
        echo "There is no release yet."
    elif is_in "refs/tags/$release" HEAD; then
        echo "Nothing to do: the newest release, $release, is installed."
    elif commit_at "$skip_ref" >/dev/null && is_in "refs/tags/$release" "$skip_ref"; then
        echo "Not installing $release, because it did not start here or somebody went back from it."
        echo "To try it again: ./deploy/update.sh $release"
    else
        installing=$release
        tests_passed "$(commit_at "refs/tags/$release")" ||
            fail "the tests of $release have not passed, or not yet, so nothing has changed."
        # If somebody stops this, wait for update.sh to go back.
        trap : HUP INT TERM
        ./deploy/update.sh "$release"
    fi
}

# Pass on what went wrong, and end with the same status, which systemd shows.
end_look() {
    status=$?
    [ "$status" = 0 ] || update_failed "$installing" || true
    exit "$status"
}

need_root() {
    [ "$(id -u)" = 0 ] || fail "put sudo in front."
    command -v systemctl >/dev/null && [ -d /run/systemd/system ] ||
        fail "this machine does not use systemd. Run ./deploy/auto-update.sh now every night
another way, such as from cron."
}

# Whether the folder's owner can update without being root.
owner_can() {
    [ "$owner" != root ] && command -v sudo >/dev/null &&
        sudo -H -u "$owner" sh -c 'docker info >/dev/null 2>&1 && [ -w .env ]'
}

switch_on() {
    need_root
    need_env
    need_programs
    need_checkout
    updates_on || [ ! -e "$units/$unit.timer" ] ||
        fail "another folder has them on already: $(sed -n '1s/^# Made by //p' "$units/$unit.timer")
Switch them off first: sudo ./deploy/auto-update.sh off"
    matches "$PWD" '[A-Za-z0-9/._-]+' ||
        fail "the path of this folder may only have letters, digits and / . _ -"
    owner=$(ls -ld . | awk '{ print $3 }')
    if ! owner_can; then
        owner=root
        need_docker
    fi
    cat >"$units/$unit.service" <<END
$made_by
[Unit]
Description=Install a new release from $PWD
Wants=network-online.target
After=network-online.target docker.service

[Service]
Type=oneshot
User=$owner
ExecStart=/bin/sh $PWD/deploy/auto-update.sh now
TimeoutStartSec=1h
# For going back to the old version, if it is stopped halfway.
TimeoutStopSec=10min
END
    cat >"$units/$unit.timer" <<END
$made_by
[Unit]
Description=Look for a new release every night

[Timer]
OnCalendar=*-*-* $updates_at
RandomizedDelaySec=30min
Persistent=true

[Install]
WantedBy=timers.target
END
    systemctl daemon-reload
    systemctl enable --now "$unit.timer"
    set_value AUTO_UPDATE 1 || fail "could not write .env"
    echo "On. Every night after $updates_at, $owner installs the newest release if there is a new one."
    echo "When it looks next:  systemctl list-timers $unit.timer"
    echo "What it did:         journalctl -u $unit"
    [ "$owner" != root ] || warn_of_other_owners
}

switch_off() {
    need_root
    [ ! -e .env ] || set_value AUTO_UPDATE 0 || fail "could not write .env"
    [ -e "$units/$unit.timer" ] || {
        echo "It is off already."
        return
    }
    systemctl disable --now "$unit.timer"
    # An update that is running goes on to its end.
    rm -f "${units:?}/$unit.timer" "${units:?}/$unit.service"
    systemctl daemon-reload
    echo "Off. To update by hand: ./deploy/update.sh"
}

case $#:${1:-} in
1:on) switch_on ;;
1:off) switch_off ;;
1:now)
    installing=
    trap end_look EXIT
    update_now
    exit # read nothing more from this file: the update can have changed it
    ;;
*) fail "say what to do: on, off or now" ;;
esac
