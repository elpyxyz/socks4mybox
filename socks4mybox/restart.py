"""Asking the machine to start the containers again with other settings in .env.

Only Docker can change those, and whoever controls Docker controls the machine, so
the proxy cannot do it. It leaves a request in the folder of its database instead.
deploy/apply-settings.sh, which runs in the helper container or on the machine, picks
that up through this module's command line, checks it again and has Docker apply it.
"""

import argparse
import ipaddress
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path

DEFAULT_MEMORY = 512
LEAST_MEMORY, MOST_MEMORY = 256, 4096
# Docker opens each one by itself, so many of them can bring the machine to a halt.
MOST_UDP_PORTS = 1000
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


def _number(text: str) -> int:
    """Only plain digits, unlike int(); anything else is -1."""
    return int(text) if re.fullmatch("[0-9]{1,5}", text) else -1


def check_memory(text: str) -> str:
    megabytes = _number(text.strip())
    if not LEAST_MEMORY <= megabytes <= MOST_MEMORY:
        raise ValueError(f"Memory must be between {LEAST_MEMORY} and {MOST_MEMORY} MB.")
    return str(megabytes)


def check_host(text: str) -> str:
    """Return the address as Docker wants it, with IPv6 in brackets."""
    try:
        address = ipaddress.ip_address(text.strip().removeprefix("[").removesuffix("]"))
        if getattr(address, "scope_id", None):
            raise ValueError
    except ValueError:
        raise ValueError(
            f"“{text}” is not an IP address. Use 127.0.0.1 for this machine only, or "
            "0.0.0.0 to let other machines in."
        ) from None
    return f"[{address}]" if address.version == 6 else str(address)


def check_port(text: str) -> str:
    port = _number(text.strip())
    if not 1 <= port <= 65535:
        raise ValueError(f"“{text}” is not a port. It must be between 1 and 65535.")
    return str(port)


def check_ports(text: str) -> str:
    first, dash, last = text.partition("-")
    try:
        first = check_port(first)
        last = check_port(last) if dash else first
    except ValueError:
        raise ValueError(f"“{text}” is not a range of ports, such as 20000-20099.") from None
    if not 0 <= int(last) - int(first) < MOST_UDP_PORTS:
        raise ValueError(
            f"UDP ports must go from low to high, with at most {MOST_UDP_PORTS} of them."
        )
    return f"{first}-{last}" if dash else first


# What can be asked for, by its name in .env. apply-settings.sh has the same list.
CHECKS = {
    "SOCKS_BIND": check_host,
    "SOCKS_PORT": check_port,
    "UDP_PORTS": check_ports,
    "UI_DOMAIN": check_domain,
    "UI_BIND": check_host,
    "UI_PORT": check_port,
    "PROXY_MEMORY": check_memory,
}


def check(asked: Mapping[str, object], now: Mapping[str, str]) -> dict[str, str]:
    """Return all settings, with those in ``asked`` instead of the ones ``now``.

    Raises ValueError, worded for the web UI.
    """
    values = {name: now[name] for name in CHECKS if name in now}
    for name, value in asked.items():
        if name not in CHECKS or not isinstance(value, str):
            raise ValueError(f"“{name}” cannot be set to that.")
        # What is in .env can be more than one domain, or localhost. It may stay.
        if value.strip() != values.get(name):
            values[name] = CHECKS[name](value)
    for name, value in values.items():
        if not value.isprintable():
            raise ValueError(f"{name} in .env has characters that cannot be shown.")

    def taken(port: str, *others: str) -> bool:
        return values != dict(now) and values.get(port) in others

    # Docker would refuse the same port twice, but only after stopping everything.
    hosts = {values.get("SOCKS_BIND"), values.get("UI_BIND")}
    if (len(hosts) == 1 or hosts & {"0.0.0.0", "[::]"}) and taken(
        "SOCKS_PORT", values.get("UI_PORT", "")
    ):
        raise ValueError("The proxy and the web UI need different ports.")
    if values.get("UI_DOMAIN") and (
        taken("SOCKS_PORT", "80", "443") or taken("UI_PORT", "80", "443")
    ):
        raise ValueError("Ports 80 and 443 are for the web UI’s domain.")
    return values


class RestartRequests:
    """The latest request and what became of it, as files both sides can reach."""

    def __init__(self, folder: str | Path) -> None:
        self._request = Path(folder, "restart-request")
        self._watched = Path(folder, "restart-watched")
        self._taken = Path(folder, "restart-taken")
        self._error = Path(folder, "restart-error")

    # For the web UI

    def ask(self, values: Mapping[str, str]) -> None:
        self.cancel()
        new = self._request.with_suffix(".new")
        new.write_text("".join(f"{name}={value}\n" for name, value in values.items()))
        new.replace(self._request)

    def cancel(self) -> None:
        for path in (self._request, self._taken, self._error):
            path.unlink(missing_ok=True)

    def state(self) -> dict:
        request = None
        if text := _read(self._request):
            request = {
                "values": dict(line.split("=", 1) for line in text.splitlines()),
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
