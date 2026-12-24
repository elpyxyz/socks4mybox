"""Counting what clients do, so that none can guess endlessly or crowd others out."""

import contextlib
import ipaddress
import time
from collections import Counter
from collections.abc import Hashable, Iterator


def network(host: str) -> str:
    """What to count a client by: its IPv4 address, or its IPv6 network.

    A single IPv6 user has a whole /64 of addresses to choose from.
    """
    try:
        address = ipaddress.ip_address(host.partition("%")[0])
    except ValueError:
        return host
    if address.version == 4:
        return str(address)
    return str(ipaddress.ip_network((address, 64), strict=False))


class Throttle:
    """Blocks a key for a while after too many failures."""

    def __init__(self, failures: int = 10, seconds: float = 60) -> None:
        self._limit = failures
        self._seconds = seconds
        self._failures: dict[Hashable, list[float]] = {}
        self._swept = 0.0

    def __len__(self) -> int:
        return len(self._failures)

    def blocked(self, key: Hashable) -> bool:
        return len(self._recent(key)) >= self._limit

    def failed(self, key: Hashable) -> None:
        now = time.monotonic()
        if now - self._swept > self._seconds:
            self._swept = now
            self._failures = {
                key: recent for key in self._failures if (recent := self._recent(key))
            }
        self._failures[key] = [*self._recent(key), now]

    def _recent(self, key: Hashable) -> list[float]:
        since = time.monotonic() - self._seconds
        return [when for when in self._failures.get(key, ()) if when > since]


class LimitReached(Exception):
    pass


class Shares:
    """Counts how much of something each key holds."""

    def __init__(self) -> None:
        self._held: Counter[Hashable] = Counter()

    @contextlib.contextmanager
    def hold(self, key: Hashable, limit: int) -> Iterator[None]:
        """Hold one more for the length of the block, or raise LimitReached."""
        if self._held[key] >= limit:
            raise LimitReached
        self._held[key] += 1
        try:
            yield
        finally:
            self._held[key] -= 1
            if not self._held[key]:
                del self._held[key]
