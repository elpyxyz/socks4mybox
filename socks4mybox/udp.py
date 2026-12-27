"""Relaying datagrams for one UDP ASSOCIATE request."""

import asyncio
import contextlib
import logging
import socket
import time
from collections.abc import Callable

from . import protocol
from .protocol import ProtocolError, Reply, RequestError
from .resolver import Resolver
from .udp_ports import UdpPorts, bind

log = logging.getLogger(__name__)

# Datagrams carry no login, so all that ties them to the client is the address and
# port they come from. A client can announce its port, which then gets the relay.
# Otherwise the first port to send does, except those of senders seen guessing. If
# another one of the same address turns up soon after that, or once the first is
# quiet, there is no telling which is the client, and the relay ends. In between, it
# is ignored, and also while someone there is guessing: ending is what they are after.
SETTLED_AFTER = 10
QUIET_AFTER = 30
# Datagrams are dropped, as a busy network would, rather than queued beyond this.
SEND_BUFFER = 256 * 1024
NAME_LIFETIME = 60
NAMES_KEPT = 256
LOOKUPS_AT_ONCE = 4
WAITING_BYTES = 256 * 1024
# What keeping a datagram takes besides its payload, which may be empty.
WAITING_OVERHEAD = 128
LOOKUP_TIMEOUT = 10


class _Endpoint(asyncio.DatagramProtocol):
    """Hands every datagram a socket receives to a function."""

    def __init__(
        self,
        receive: Callable[[bytes, tuple], None],
        closed: Callable[[], None] = lambda: None,
    ) -> None:
        self._receive = receive
        self._closed = closed

    def datagram_received(self, data: bytes, source: tuple) -> None:
        self._receive(data, source)

    def connection_lost(self, error: Exception | None) -> None:
        # The socket itself is closed right after this.
        asyncio.get_running_loop().call_soon(self._closed)

    def error_received(self, error: Exception) -> None:
        # Such as an unreachable network. UDP senders are not told of losses.
        log.debug("datagram lost: %s", error)


class UdpRelay:
    """Two sides: ``port``, where the client sends, and sockets facing out.

    ``count_sent`` is called with a payload's size, host and port, and the address
    of the host, or "" while that is being looked up,
    ``count_received`` with its size. ``end_disputed`` is called when the client
    can no longer be told from someone else at its address. ``announced`` is the
    host and port the client said it will send from, or zeros, and ``owner`` is whose
    share of the name lookups to use.
    """

    def __init__(
        self,
        client_host: str,
        announced: tuple[str, int],
        ports: UdpPorts,
        resolver: Resolver,
        owner: str,
        count_sent: Callable[[int, str, int, str], None],
        count_received: Callable[[int], None],
        end_disputed: Callable[[], None],
    ) -> None:
        self.port = 0
        self._client_host = client_host
        self._announced_port = announced[1]
        # With another host there may be a NAT, which can change the port as well.
        self._only_announced = announced[1] != 0 and announced[0] == client_host
        self._ports = ports
        self._resolver = resolver
        self._owner = owner
        self._client: tuple | None = None
        self._first_heard = 0.0
        self._last_heard = 0.0
        self._count_sent = count_sent
        self._count_received = count_received
        self._end_disputed = end_disputed
        self._inside: asyncio.DatagramTransport | None = None
        self._outside: dict[int, asyncio.DatagramTransport] = {}
        # Looked-up names: the address family, the address and when it expires.
        self._names: dict[str, tuple[int, str, float]] = {}
        # Datagrams, as port and payload, waiting for their name's lookup.
        self._waiting: dict[str, list[tuple[int, bytes]]] = {}
        self._waiting_bytes = 0
        self._lookups: set[asyncio.Task] = set()

    async def open(self, family: int, address: tuple) -> None:
        """Listen on ``address``, on a port of its own."""

        def closed() -> None:
            self._ports.release(self.port, self._client)

        try:
            inside = self._ports.bind(family, address)
            self.port = inside.getsockname()[1]
            self._inside = await _endpoint(inside, self._from_client, closed)
            for kind, anywhere in (
                (socket.AF_INET, "0.0.0.0"),
                (socket.AF_INET6, "::"),
            ):
                # Either family may be missing on this machine.
                with contextlib.suppress(OSError):
                    outside = bind(kind, (anywhere, 0), 0)
                    self._outside[kind] = await _endpoint(outside, self._from_outside)
        except OSError as error:
            raise RequestError(
                Reply.GENERAL_FAILURE, f"cannot open a UDP port: {error}"
            ) from error

    def close(self) -> None:
        for lookup in self._lookups:
            lookup.cancel()
        for transport in (self._inside, *self._outside.values()):
            if transport:
                transport.abort()

    def _from_client(self, data: bytes, source: tuple) -> None:
        if source[0] != self._client_host:
            return
        announced = source[1] == self._announced_port
        if not announced and (self._only_announced or self._ports.is_guesser(source)):
            return
        now = time.monotonic()
        if source != self._client:
            if self._client is None or announced:
                self._client = source
                self._first_heard = now
            else:
                if self._disputed(self._client, now):
                    self.close()
                    self._end_disputed()
                return
        self._last_heard = now
        try:
            host, port, payload = protocol.decode_datagram(data)
            address = self._resolver.address(host)
        except (ProtocolError, RequestError) as error:
            log.debug("datagram dropped: %s", error)
            return

        # Only true addresses go straight to a socket: given a name, it would hold
        # up everyone while it looks that up.
        ip = ""
        if address:
            ip = address[1]
            self._send(*address, port, payload)
        elif (known := self._names.get(host)) and known[2] > now:
            ip = known[1]
            self._send(known[0], known[1], port, payload)
        elif self._waiting_bytes + _size_waiting(payload) > WAITING_BYTES:
            return
        elif host in self._waiting:
            self._waiting[host].append((port, payload))
            self._waiting_bytes += _size_waiting(payload)
        elif len(self._waiting) < LOOKUPS_AT_ONCE:
            self._waiting[host] = [(port, payload)]
            self._waiting_bytes += _size_waiting(payload)
            lookup = asyncio.create_task(self._look_up(host))
            self._lookups.add(lookup)
            lookup.add_done_callback(self._lookups.discard)
        else:
            return
        self._count_sent(len(payload), host, port, ip)

    def _disputed(self, client: tuple, now: float) -> bool:
        """Whether another sender than ``client`` might be the true client."""
        if client[1] == self._announced_port:
            return False
        if self._ports.is_guessed_from(self._client_host):
            return False
        settled = now - self._first_heard >= SETTLED_AFTER
        quiet = now - self._last_heard >= QUIET_AFTER
        return quiet or not settled

    async def _look_up(self, host: str) -> None:
        try:
            async with asyncio.timeout(LOOKUP_TIMEOUT):
                found = await self._resolver.look_up(host, self._owner)
        except (OSError, ValueError, RequestError) as error:
            log.debug("datagrams to %r dropped: %s", host, error)
            return
        finally:
            waiting = self._waiting.pop(host)
            self._waiting_bytes -= sum(_size_waiting(payload) for _, payload in waiting)
        for family, address in found:
            if family in self._outside:
                if len(self._names) >= NAMES_KEPT:
                    self._names.clear()
                expires = time.monotonic() + NAME_LIFETIME
                self._names[host] = family, address, expires
                for port, payload in waiting:
                    self._send(family, address, port, payload)
                return

    def _send(self, family: int, host: str, port: int, payload: bytes) -> None:
        if transport := self._outside.get(family):
            _send(transport, payload, (host, port))

    def _from_outside(self, data: bytes, source: tuple) -> None:
        # Anyone may answer, not only hosts the client wrote to: games and calls
        # rely on that to reach other players directly.
        if self._client and self._inside:
            wrapped = protocol.encode_datagram(source[0], source[1], data)
            _send(self._inside, wrapped, self._client)
            self._count_received(len(data))


def _size_waiting(payload: bytes) -> int:
    return len(payload) + WAITING_OVERHEAD


async def _endpoint(
    sock: socket.socket,
    receive: Callable[[bytes, tuple], None],
    closed: Callable[[], None] = lambda: None,
) -> asyncio.DatagramTransport:
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: _Endpoint(receive, closed), sock=sock
    )
    return transport


def _send(transport: asyncio.DatagramTransport, data: bytes, address: tuple) -> None:
    # The type hints of asyncio leave this method out.
    if transport.get_write_buffer_size() < SEND_BUFFER:  # type: ignore[attr-defined]
        transport.sendto(data, address)
