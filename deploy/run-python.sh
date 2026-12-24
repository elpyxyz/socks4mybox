#!/bin/sh
# Runs the proxy with plain Python, from this checkout, until you press Ctrl+C:
#
#   ./deploy/run-python.sh
#
# There is nothing to install, and no web UI: that comes with install-docker.sh.
# Options go to the proxy, such as --port 1081; --help lists them. If there is a
# users.txt in the checkout, with one username:password per line, clients must log in.
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)

python=
for name in python3 python3.14 python3.13 python3.12; do
    if "$name" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
        python=$name
        break
    fi
done
if [ -z "$python" ]; then
    echo "run-python.sh: Python 3.12 or newer is needed. See https://www.python.org/downloads/" >&2
    exit 1
fi

case " $* " in
*" --users-file"* | *" --database"*) ;; # the options say where users come from
*)
    if [ -e "$root/users.txt" ]; then
        echo "Clients must log in as a user in $root/users.txt."
        set -- --users-file "$root/users.txt" "$@"
    fi
    ;;
esac

# -P and PYTHONPATH let it run from any directory, so paths in options keep working.
export PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}"
exec "$python" -P -m socks4mybox "$@"
