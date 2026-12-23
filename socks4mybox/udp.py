"""Relaying datagrams for one UDP ASSOCIATE request."""

import asyncio
import contextlib
import errno
import ipaddress
import logging
import random
import socket
import time
from collections.abc import Callable, Sequence

from . import protocol
from .protocol import ProtocolError, Reply, RequestError

log = logging.getLogger(__name__)

# How long a client's port must be quiet before another port of the same
# address may take over. NATs, Docker's included, move idle clients to a new one.
REBIND_AFTER = 30
# Datagrams are dropped, as a busy network would, rather than queued beyond this.
SEND_BUFFER = 1024 * 1024
NAME_LIFETIME = 60
NAMES_KEPT = 256
LOOKUPS_AT_ONCE = 4
WAITING_PER_NAME = 32


class _Endpoint(asyncio.DatagramProtocol):
    """Hands every datagram a socket receives to a function."""

    def __init__(self, receive: Callable[[bytes, tuple], None]) -> None:
        self.datagram_received = receive

    def error_received(self, error: OSError) -> None:
        # Such as an unreachable network. UDP senders are not told of losses.
        log.debug("datagram lost: %s", error)


class UdpRelay:
    """Two sides: ``port``, where the client sends, and sockets facing out.

    ``count_sent`` is called with a payload's size, host and port,
    ``count_received`` with its size.
    """

    def __init__(
        self,
        client_host: str,
        count_sent: Callable[[int, str, int], None],
        count_received: Callable[[int], None],
    ) -> None:
        self.port = 0
        self._client_host = client_host
        self._client: tuple | None = None
        self._last_heard = 0.0
        self._count_sent = count_sent
        self._count_received = count_received
        self._inside: asyncio.DatagramTransport | None = None
        self._outside: dict[int, asyncio.DatagramTransport] = {}
        # Looked-up names: the address family, the address and when it expires.
        self._names: dict[str, tuple[int, str, float]] = {}
        # Datagrams, as port and payload, waiting for their name's lookup.
        self._waiting: dict[str, list[tuple[int, bytes]]] = {}
        self._lookups: set[asyncio.Task] = set()

    async def open(
        self, family: int, address: tuple, ports: Sequence[int] | None
    ) -> None:
        """Listen on ``address``, on a free one of ``ports`` or, if None, any port."""
        try:
            inside = _bind(family, address, ports)
            self.port = inside.getsockname()[1]
            self._inside = await _endpoint(inside, self._from_client)
            for kind, anywhere in (
                (socket.AF_INET, "0.0.0.0"),
                (socket.AF_INET6, "::"),
            ):
                # Either family may be missing on this machine.
                with contextlib.suppress(OSError):
                    outside = _bind(kind, (anywhere, 0), None)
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
        now = time.monotonic()
        if source != self._client:
            if self._client and now - self._last_heard < REBIND_AFTER:
                return
            self._client = source
        self._last_heard = now
        try:
            host, port, payload = protocol.decode_datagram(data)
        except ProtocolError as error:
            log.debug("datagram dropped: %s", error)
            return

        # Only true addresses go straight to a socket: given a name, it would hold
        # up everyone while it looks that up.
        if family := _address_family(host):
            self._send(family, host, port, payload)
        elif (known := self._names.get(host)) and known[2] > now:
            self._send(known[0], known[1], port, payload)
        elif host in self._waiting:
            if len(self._waiting[host]) < WAITING_PER_NAME:
                self._waiting[host].append((port, payload))
        elif len(self._waiting) < LOOKUPS_AT_ONCE:
            self._waiting[host] = [(port, payload)]
            lookup = asyncio.create_task(self._look_up(host))
            self._lookups.add(lookup)
            lookup.add_done_callback(self._lookups.discard)
        else:
            return
        self._count_sent(len(payload), host, port)

    async def _look_up(self, host: str) -> None:
        try:
            found = await asyncio.get_running_loop().getaddrinfo(
                host, None, type=socket.SOCK_DGRAM
            )
        except (OSError, ValueError) as error:
            # ValueError covers names that cannot be encoded for a DNS lookup.
            log.debug("datagrams to %r dropped: %s", host, error)
            return
        finally:
            waiting = self._waiting.pop(host)
        for family, _type, _protocol, _name, address in found:
            if family in self._outside:
                if len(self._names) >= NAMES_KEPT:
                    self._names.clear()
                expires = time.monotonic() + NAME_LIFETIME
                self._names[host] = family, address[0], expires
                for port, payload in waiting:
                    self._send(family, address[0], port, payload)
                return

    def _send(self, family: int, host: str, port: int, payload: bytes) -> None:
        if transport := self._outside.get(family):
            _send(transport, payload, (host, port))

    def _from_outside(self, data: bytes, source: tuple) -> None:
        # Anyone may answer, not only hosts the client wrote to: games and calls
        # rely on that to reach other players directly.
        if self._client:
            _send(self._inside, protocol.encode_datagram(*source[:2], data), self._client)
            self._count_received(len(data))


def _address_family(host: str) -> int | None:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if address.version == 4:
        return socket.AF_INET
    return None if address.scope_id else socket.AF_INET6


def _bind(family: int, address: tuple, ports: Sequence[int] | None) -> socket.socket:
    host, _port, *rest = address
    # In random order, so that a port just given up is rarely the next one used.
    for port in [0] if ports is None else random.sample(ports, len(ports)):
        sock = socket.socket(family, socket.SOCK_DGRAM)
        try:
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind((host, port, *rest))
            return sock
        except OSError as error:
            sock.close()
            if error.errno != errno.EADDRINUSE:
                raise
    raise OSError(errno.EADDRINUSE, "all UDP ports are in use")


async def _endpoint(
    sock: socket.socket, receive: Callable[[bytes, tuple], None]
) -> asyncio.DatagramTransport:
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: _Endpoint(receive), sock=sock
    )
    return transport


def _send(transport: asyncio.DatagramTransport, data: bytes, address: tuple) -> None:
    if transport.get_write_buffer_size() < SEND_BUFFER:
        transport.sendto(data, address)
