"""The UDP ports for relays, and who has been trying them without having one.

Datagrams carry no login. What a client knows and a stranger at the same address
does not is which port it was given. So the proxy listens on the ports it has not
given out as well: whoever sends to those is guessing.
"""

import asyncio
import contextlib
import errno
import random
import socket
import time
from collections.abc import Iterable, Sequence

# Clients may keep sending for a moment to a port they lost, say when the proxy
# restarts, so nobody is taken for a guesser for long.
REMEMBERED = 60
GUESSERS_KEPT = 10_000
# Enough to notice anyone who tries many, without opening a file for each of a
# range of thousands.
PORTS_WATCHED = 500

type _Place = tuple[int, tuple]  # the address family and the address


class UdpPorts:
    """Gives out ``ports``, or, if None, any free ones, which are not watched."""

    def __init__(self, ports: Sequence[int] | None) -> None:
        self._ports = ports
        self._places: list[_Place] = []
        self._watched: set[int] = set()
        self._watching: dict[int, list[socket.socket]] = {}
        self._last_clients: dict[int, tuple] = {}
        # When each sender, and each address, last tried a port not given out.
        self._guessers = _Recent()
        self._guessing_hosts = _Recent()

    def watch(self, places: Iterable[_Place]) -> None:
        """Start noticing who sends to unused ports at these addresses."""
        if self._ports is None:
            return
        self._places = list(places)
        count = min(len(self._ports), PORTS_WATCHED)
        self._watched = set(random.sample(self._ports, count))
        for port in self._watched:
            self._watch(port)

    def close(self) -> None:
        self._watched.clear()
        for port in list(self._watching):
            self._unwatch(port)

    def bind(self, family: int, address: tuple) -> socket.socket:
        """Open a free port for a relay; ``release`` it afterwards."""
        if self._ports is None:
            return bind(family, address, 0)
        # In random order, so that a port just given up is rarely the next one used.
        for port in random.sample(self._ports, len(self._ports)):
            self._unwatch(port)
            try:
                return bind(family, address, port)
            except OSError as error:
                self._watch(port)
                if error.errno != errno.EADDRINUSE:
                    raise
        raise OSError(errno.EADDRINUSE, "all UDP ports are in use")

    def release(self, port: int, client: tuple | None) -> None:
        """Take back a port, once its socket is closed, that ``client`` used."""
        if port in self._watched:
            if client:
                self._last_clients[port] = client[:2]
            self._watch(port)

    def is_guesser(self, source: tuple) -> bool:
        return source[:2] in self._guessers

    def is_guessed_from(self, host: str) -> bool:
        """Whether anyone at this address is trying ports."""
        return host in self._guessing_hosts

    def _watch(self, port: int) -> None:
        if port not in self._watched or port in self._watching:
            return
        loop = asyncio.get_running_loop()
        self._watching[port] = []
        for family, address in self._places:
            # In use by another program, or by a relay at another address.
            with contextlib.suppress(OSError):
                sock = bind(family, address, port)
                sock.setblocking(False)
                try:
                    loop.add_reader(sock, self._guessed, sock, port)
                except NotImplementedError:  # on Windows
                    sock.close()
                    continue
                self._watching[port].append(sock)

    def _unwatch(self, port: int) -> None:
        for sock in self._watching.pop(port, ()):
            asyncio.get_running_loop().remove_reader(sock)
            sock.close()

    def _guessed(self, sock: socket.socket, port: int) -> None:
        try:
            _, source = sock.recvfrom(1)
        except OSError:
            return
        if self._last_clients.get(port) != source[:2]:
            self._guessers.add(source[:2])
            self._guessing_hosts.add(source[0])


class _Recent:
    """What was added in the last while, up to a number of things."""

    def __init__(self) -> None:
        self._added: dict[object, float] = {}

    def __contains__(self, item: object) -> bool:
        added = self._added.get(item)
        return added is not None and time.monotonic() - added < REMEMBERED

    def add(self, item: object) -> None:
        self._added.pop(item, None)  # so that the oldest stay in front
        self._added[item] = time.monotonic()
        if len(self._added) > GUESSERS_KEPT:
            del self._added[next(iter(self._added))]


def bind(family: int, address: tuple, port: int) -> socket.socket:
    host, _port, *rest = address
    sock = socket.socket(family, socket.SOCK_DGRAM)
    try:
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind((host, port, *rest))
    except OSError:
        sock.close()
        raise
    return sock
