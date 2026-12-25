"""Asking the machine to start the containers again with another domain or memory.

Only Docker can change those, and whoever controls Docker controls the machine, so
the proxy cannot do it. It leaves a request in the folder of its database instead.
deploy/apply-settings.sh, which runs in the helper container or on the machine, picks
that up through this module's command line, checks it again and has Docker apply it.
"""

import argparse
import os
import re
import time
from pathlib import Path

DEFAULT_MEMORY = 512
LEAST_MEMORY, MOST_MEMORY = 256, 4096
# How long the script waits for a request before it asks anew. If somebody stops the
# script, its command in the container goes on for as long as this.
WAIT_SECONDS = 50
# The script says every second that it is there, but takes a moment to ask anew.
WATCHED_SECONDS = 10
# Longer than the script tries to apply a request and then to undo it.
APPLYING_SECONDS = 8 * 60

_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN = re.compile(rf"({_LABEL}\.)+[a-z]([a-z0-9-]{{0,61}}[a-z0-9])")


def check_domain(text: str) -> str:
    """Return it as Caddy wants it; "" is no domain. Raises ValueError."""
    domain = text.strip().lower().removesuffix(".")
    if domain and (len(domain) > 253 or not _DOMAIN.fullmatch(domain)):
        raise ValueError(f"“{text}” is not a domain, such as proxy.example.com.")
    return domain


def check_memory(megabytes: object) -> int:
    if type(megabytes) is not int or not LEAST_MEMORY <= megabytes <= MOST_MEMORY:
        raise ValueError(f"Memory must be between {LEAST_MEMORY} and {MOST_MEMORY} MB.")
    return megabytes


class RestartRequests:
    """The latest request and what became of it, as files both sides can reach."""

    def __init__(self, folder: str | Path) -> None:
        self._request = Path(folder, "restart-request")
        self._watched = Path(folder, "restart-watched")
        self._taken = Path(folder, "restart-taken")
        self._error = Path(folder, "restart-error")

    # For the web UI

    def ask(self, domain: str, memory: int) -> None:
        self.cancel()
        new = self._request.with_suffix(".new")
        new.write_text(f"UI_DOMAIN={domain}\nPROXY_MEMORY={memory}\n")
        new.replace(self._request)

    def cancel(self) -> None:
        for path in (self._request, self._taken, self._error):
            path.unlink(missing_ok=True)

    def state(self) -> dict:
        request = None
        if text := _read(self._request):
            values = dict(line.split("=", 1) for line in text.splitlines())
            request = {
                "domain": values["UI_DOMAIN"],
                "memory": int(values["PROXY_MEMORY"]),
                "applying": _age(self._taken) < APPLYING_SECONDS,
            }
        return {
            "request": request,
            "watched": _age(self._watched) < WATCHED_SECONDS,
            "error": _read(self._error),
        }

    # For the script

    def take(self) -> str:
        """The request, or "". It stays until the script says how it went."""
        return _read(self._request)

    def start(self, request: str) -> None:
        """Note that the script is applying it. That ``wait`` has returned it does
        not mean so: the script may be gone while its command here went on.
        """
        if self._is_latest(request):
            self._taken.touch()

    def wait(self) -> str:
        end = time.monotonic() + WAIT_SECONDS
        while True:
            self._watched.touch()
            request = self.take()
            if request or time.monotonic() > end:
                return request
            time.sleep(1)

    def finish(self, request: str, error: str = "") -> None:
        if not self._is_latest(request):
            return
        self.cancel()
        if error:
            self._error.write_text(error[:500])

    def _is_latest(self, request: str) -> bool:
        """Whether there is no newer one, and it was not cancelled."""
        return _read(self._request).strip() == request.strip() != ""


def _read(path: Path) -> str:
    try:
        return path.read_text()
    except FileNotFoundError:
        return ""


def _age(path: Path) -> float:
    try:
        return abs(time.time() - os.stat(path).st_mtime)
    except FileNotFoundError:
        return float("inf")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="socks4mybox.restart", description="Used by deploy/apply-settings.sh."
    )
    parser.add_argument("folder")
    parser.add_argument("action", choices=("take", "wait", "start", "finish"))
    parser.add_argument("request", nargs="?", default="")
    parser.add_argument("error", nargs="?", default="")
    args = parser.parse_args()
    requests = RestartRequests(args.folder)
    if args.action == "finish":
        requests.finish(args.request, args.error)
    elif args.action == "start":
        requests.start(args.request)
    else:
        print(requests.take() if args.action == "take" else requests.wait(), end="")


if __name__ == "__main__":
    main()
