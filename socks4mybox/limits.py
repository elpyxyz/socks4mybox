"""Counting what clients do, so that none can guess endlessly or crowd others out."""

import contextlib
import ipaddress
import time
from collections import Counter
from collections.abc import Callable, Hashable, Iterator


# IPv6 users get networks of these sizes, so guesses are counted for each. There may
# be several users in the larger ones, which are allowed this many times as much.
_LARGER_NETWORKS = {56: 4, 48: 16}

# A password that looks this good is not found by trying them all, but could be on a
# list if someone made it up. Such ones may be tried this many times as often.
_STRONG_LENGTH = 16
_STRONG_VARIETY = 10
_STRONG_TIMES = 10


def network(host: str, size: int = 64) -> str:
    """What to count a client by: its IPv4 address, or its IPv6 network.

    A single IPv6 user has a whole /64 of addresses to choose from.
    """
    try:
        address = ipaddress.ip_address(host.partition("%")[0])
    except ValueError:
        return host
    if address.version == 4:
        return str(address)
    return str(ipaddress.ip_network((address, size), strict=False))


class Throttle:
    """Blocks a key for a while after too many failures."""

    def __init__(self, failures: int = 10, seconds: float = 60) -> None:
        self.limit = failures
        self._seconds = seconds
        self._failures: dict[Hashable, list[float]] = {}
        self._swept = 0.0

    def __len__(self) -> int:
        return len(self._failures)

    def blocked(self, key: Hashable, times: int = 1) -> bool:
        """Whether ``key`` has failed too often, or ``times`` as often as that."""
        return len(self._recent(key)) >= self.limit * times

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


def allowance(password: bytes) -> int:
    """How many times the usual limit passwords like this one may be tried."""
    strong = len(password) >= _STRONG_LENGTH and len(set(password)) >= _STRONG_VARIETY
    return _STRONG_TIMES if strong else 1


class LoginThrottle:
    """Limits wrong passwords by where they come from and for whom.

    Several people can be behind one address, so a block lets one of them lock out
    the others. To make that harder for who has a strong password, those are counted
    separately and have a higher limit; see ``allowance``.
    """

    def __init__(self, failures: int = 10) -> None:
        self._throttle = Throttle(failures)

    def configure(self, failures: int) -> None:
        """Use another limit from now on, also for what has been counted."""
        self._throttle.limit = failures

    def refuses(self, client: str, name: Hashable, password: bytes) -> bool:
        """Whether to turn a login down without looking at the password."""
        kind = allowance(password)
        return any(
            self._throttle.blocked((place, name, kind), times * kind)
            for place, times in _places(client).items()
        )

    def failed(self, client: str, name: Hashable, password: bytes) -> None:
        for place in _places(client):
            self._throttle.failed((place, name, allowance(password)))


def _places(client: str) -> dict[str, int]:
    """What to count a client by, and how many times the usual limit each allows."""
    larger = {network(client, size): times for size, times in _LARGER_NETWORKS.items()}
    return larger | {network(client): 1}  # the only one if it is not an IPv6 address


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


class Queue:
    """Places for clients that are still logging in.

    When all are taken, the oldest has to go. A real client needs its place only for
    a moment, so this hits those that hold on to one to keep others out.
    """

    def __init__(self) -> None:
        self._held: dict[Hashable, dict[object, Callable[[], object]]] = {}

    @contextlib.contextmanager
    def hold(
        self, key: Hashable, limit: int, leave: Callable[[], object]
    ) -> Iterator[bool]:
        """Hold a place for the length of the block, or until ``leave`` is called.

        Yields whether another one had to leave for this.
        """
        held = self._held.setdefault(key, {})
        full = len(held) >= limit
        if full:
            held.pop(next(iter(held)))()
        place = object()
        held[place] = leave
        try:
            yield full
        finally:
            held.pop(place, None)
            if not held:
                self._held.pop(key, None)
