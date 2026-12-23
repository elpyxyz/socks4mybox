"""The proxy server: handshake, outgoing connection, and relaying."""

import asyncio
import contextlib
import errno
import hmac
import itertools
import logging
import socket
import time
from collections import deque
from collections.abc import Callable, Coroutine, Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from . import protocol
from .gssapi_login import GssapiLogin, LoginRefused, ProtectedWriter, Reader, Writer
from .protocol import Command, Method, ProtocolError, Reply, RequestError
from .udp import UdpRelay

log = logging.getLogger(__name__)

CHUNK_SIZE = 64 * 1024
HAPPY_EYEBALLS_DELAY = 0.25
EVENTS_KEPT = 100

_REPLY_BY_ERRNO = {
    errno.ECONNREFUSED: Reply.CONNECTION_REFUSED,
    errno.ENETUNREACH: Reply.NETWORK_UNREACHABLE,
    errno.EHOSTUNREACH: Reply.HOST_UNREACHABLE,
    errno.ETIMEDOUT: Reply.HOST_UNREACHABLE,
}


@dataclass
class Connection:
    """One relayed connection, or UDP relay with the destination it last sent to.

    ``sent`` and ``received`` are the client's view.
    """

    id: int
    client: str
    user: str | None
    host: str
    port: int
    task: asyncio.Task = field(repr=False)
    started: float = field(default_factory=time.time)
    sent: int = 0
    received: int = 0
    udp: bool = False

    @property
    def target(self) -> str:
        address = _format_address((self.host, self.port)) if self.host else ""
        return f"UDP {address}".rstrip() if self.udp else address


@dataclass
class Event:
    """Something that ended: a connection, a request or a login attempt."""

    kind: str  # "closed", "failed" or "login"
    client: str
    user: str | None = None
    target: str = ""
    detail: str = ""
    sent: int = 0
    received: int = 0
    seconds: float = 0
    time: float = field(default_factory=time.time)


class Socks5Server:
    """A SOCKS5 server supporting the CONNECT and UDP ASSOCIATE commands.

    With neither ``users`` nor ``gssapi`` anyone may connect. Otherwise clients
    must log in, with a username and password from ``users`` or through
    ``gssapi``, whichever of the two are set.

    Each UDP relay listens on a port of its own: one of ``udp_ports``, or any free
    port. Clients are told to send to ``udp_address``, by default the address they
    reached the server on, which is wrong for them if there is a NAT in between.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 1080,
        *,
        users: Mapping[str, str] | None = None,
        gssapi: GssapiLogin | None = None,
        handshake_timeout: float = 10,
        connect_timeout: float = 10,
        udp_ports: Sequence[int] | None = None,
        udp_address: str | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._users = (
            None
            if users is None
            else {name.encode(): password.encode() for name, password in users.items()}
        )
        self._gssapi = gssapi
        self._handshake_timeout = handshake_timeout
        self._connect_timeout = connect_timeout
        self._udp_ports = udp_ports
        self._udp_address = udp_address
        self._server: asyncio.Server | None = None
        self._clients: set[asyncio.Task] = set()
        self._ids = itertools.count(1)
        self.connections: dict[int, Connection] = {}
        self.events: deque[Event] = deque(maxlen=EVENTS_KEPT)
        self.opened = 0
        self.sent = 0
        self.received = 0

    @property
    def addresses(self) -> list[tuple]:
        """The socket addresses the server is listening on."""
        return [sock.getsockname() for sock in self._server.sockets]

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._serve_client, self._host, self._port
        )

    async def close(self) -> None:
        """Stop listening and end every open connection."""
        self._server.close()
        clients = list(self._clients)
        for task in clients:
            task.cancel()
        await asyncio.gather(*clients, return_exceptions=True)

    def set_user(self, name: str, password: str) -> None:
        """Add a user or change their password, ending what the old one opened."""
        self._users[name.encode()] = password.encode()
        self._disconnect_user(name)

    def remove_user(self, name: str) -> None:
        del self._users[name.encode()]
        self._disconnect_user(name)

    def disconnect(self, connection_id: int) -> bool:
        """End one connection; return whether it was still open."""
        connection = self.connections.get(connection_id)
        if connection is None:
            return False
        connection.task.cancel()
        return True

    def _disconnect_user(self, name: str) -> None:
        for connection in self.connections.values():
            if connection.user == name:
                connection.task.cancel()

    async def _serve_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        self._clients.add(task)
        peer = _format_address(writer.get_extra_info("peername"))
        try:
            await self._run_session(reader, writer, peer)
        except asyncio.CancelledError:
            writer.transport.abort()
            raise
        except TimeoutError:
            log.info("%s: handshake timed out", peer)
        except ProtocolError as error:
            log.info("%s: not a valid SOCKS5 client: %s", peer, error)
        except (asyncio.IncompleteReadError, OSError) as error:
            log.debug("%s: connection lost: %s", peer, error)
        except Exception:
            log.exception("%s: unexpected error", peer)
        finally:
            self._clients.discard(task)
            writer.close()

    async def _run_session(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> None:
        login = None
        username = None
        target = ""
        try:
            async with asyncio.timeout(self._handshake_timeout):
                match await self._choose_method(reader, writer, peer):
                    case None:
                        return
                    case Method.GSSAPI:
                        accepted = await self._log_in_gssapi(reader, writer, peer)
                        if accepted is None:
                            return
                        # From here on everything is wrapped as agreed.
                        username, reader, writer = accepted
                    case Method.PASSWORD:
                        login = await self._log_in(reader, writer, peer)
                        if login is None:
                            return
                        username = login[0].decode()
                command, host, port = await protocol.read_request(reader)
            if command == Command.CONNECT:
                target = _format_address((host, port))
            elif command == Command.UDP_ASSOCIATE:
                target = "UDP"
                if isinstance(writer, ProtectedWriter):
                    # RFC 1961 wants each datagram protected, which is not done here.
                    raise RequestError(
                        Reply.COMMAND_NOT_SUPPORTED, "UDP with GSSAPI protection"
                    )
            else:
                raise RequestError(
                    Reply.COMMAND_NOT_SUPPORTED, f"unsupported command {command}"
                )

            def check_login() -> None:
                if login is None or self._users.get(login[0]) == login[1]:
                    return
                # Removed or given a new password since logging in.
                raise RequestError(Reply.NOT_ALLOWED, "login no longer valid")

            if command == Command.UDP_ASSOCIATE:
                await self._serve_udp(reader, writer, peer, username, check_login)
            else:
                await self._serve_connect(
                    reader, writer, peer, username, check_login, host, port
                )
        except RequestError as error:
            log.info("%s: request failed: %s", peer, error)
            reason = error.reply.name.replace("_", " ").lower()
            self.events.append(Event("failed", peer, username, target, reason))
            writer.write(protocol.encode_reply(error.reply))
            await writer.drain()

    async def _serve_connect(
        self,
        reader: Reader,
        writer: Writer,
        peer: str,
        username: str | None,
        check_login: Callable[[], None],
        host: str,
        port: int,
    ) -> None:
        upstream_reader, upstream_writer = await self._connect(host, port)
        try:
            check_login()
            connection = Connection(
                next(self._ids), peer, username, host, port, asyncio.current_task()
            )
            with self._track(connection):
                # %r keeps control characters in a client-supplied name out of the log.
                log.info("%s: connected to %r port %d", peer, host, port)
                bound = upstream_writer.get_extra_info("sockname")
                writer.write(protocol.encode_reply(Reply.SUCCEEDED, *bound[:2]))
                _enable_keepalive(writer)
                _enable_keepalive(upstream_writer)
                await _relay(
                    _copy(
                        reader,
                        upstream_writer,
                        lambda size: self._count(connection, sent=size),
                    ),
                    _copy(
                        upstream_reader,
                        writer,
                        lambda size: self._count(connection, received=size),
                    ),
                )
        except asyncio.CancelledError:
            upstream_writer.transport.abort()
            raise
        finally:
            upstream_writer.close()

    async def _serve_udp(
        self,
        reader: Reader,
        writer: Writer,
        peer: str,
        username: str | None,
        check_login: Callable[[], None],
    ) -> None:
        # The request may name the address the client will send from. It is not
        # used: most clients leave it out, and behind a NAT it is wrong.
        connection = Connection(
            next(self._ids), peer, username, "", 0, asyncio.current_task(), udp=True
        )

        def count_sent(size: int, host: str, port: int) -> None:
            connection.host, connection.port = host, port
            self._count(connection, sent=size)

        relay = UdpRelay(
            writer.get_extra_info("peername")[0],
            count_sent,
            lambda size: self._count(connection, received=size),
        )
        local = writer.get_extra_info("sockname")
        try:
            family = writer.get_extra_info("socket").family
            await relay.open(family, local, self._udp_ports)
            check_login()
            with self._track(connection):
                log.info("%s: relaying UDP on port %d", peer, relay.port)
                address = self._udp_address or local[0]
                writer.write(protocol.encode_reply(Reply.SUCCEEDED, address, relay.port))
                # A vanished client would otherwise keep its port for hours.
                _enable_keepalive(writer, idle=60)
                # The relay lasts as long as this connection, which carries no more.
                while await reader.read(CHUNK_SIZE):
                    pass
        finally:
            relay.close()

    @contextlib.contextmanager
    def _track(self, connection: Connection) -> Iterator[None]:
        """List a connection as open, and afterwards as closed."""
        self.connections[connection.id] = connection
        self.opened += 1
        try:
            yield
        finally:
            del self.connections[connection.id]
            self.events.append(
                Event(
                    "closed",
                    connection.client,
                    connection.user,
                    connection.target,
                    sent=connection.sent,
                    received=connection.received,
                    seconds=time.time() - connection.started,
                )
            )

    def _count(self, connection: Connection, sent: int = 0, received: int = 0) -> None:
        connection.sent += sent
        connection.received += received
        self.sent += sent
        self.received += received

    async def _choose_method(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> Method | None:
        """Tell the client which method to use, if it offers one we accept."""
        accepted = []
        if self._gssapi is not None:
            accepted.append(Method.GSSAPI)
        if self._users is not None:
            accepted.append(Method.PASSWORD)
        offered = await protocol.read_methods(reader)
        for method in accepted or [Method.NO_AUTH]:
            if method in offered:
                writer.write(bytes([protocol.VERSION, method]))
                await writer.drain()
                return method
        log.info("%s: offered no acceptable authentication method", peer)
        self.events.append(Event("login", peer, detail="did not offer a login"))
        writer.write(bytes([protocol.VERSION, Method.NONE_ACCEPTABLE]))
        await writer.drain()
        return None

    async def _log_in_gssapi(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> tuple[str, Reader, Writer] | None:
        """Return the principal and the streams to go on with, if accepted."""
        try:
            return await self._gssapi.accept(reader, writer)
        except LoginRefused as error:
            log.warning("%s: GSSAPI login failed for %r: %s", peer, error.principal, error)
            self.events.append(
                Event("login", peer, error.principal, detail="GSSAPI login refused")
            )
            return None

    async def _log_in(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> tuple[bytes, bytes] | None:
        """Return the username and password the client logged in with, if valid."""
        username, password = await protocol.read_login(reader)
        expected = self._users.get(username)
        # Compare for unknown users too, so timing does not reveal who exists.
        matches = hmac.compare_digest(password, expected or b"")
        accepted = expected is not None and matches
        writer.write(bytes([protocol.LOGIN_VERSION, 0 if accepted else 1]))
        await writer.drain()
        if not accepted:
            log.warning("%s: login failed for %r", peer, username)
            name = username.decode(errors="replace")
            self.events.append(Event("login", peer, name, detail="wrong login"))
        return (username, password) if accepted else None

    async def _connect(
        self, host: str, port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        target = f"{host!r} port {port}"
        try:
            async with asyncio.timeout(self._connect_timeout):
                return await asyncio.open_connection(
                    host,
                    port,
                    happy_eyeballs_delay=HAPPY_EYEBALLS_DELAY,
                    all_errors=True,
                )
        except TimeoutError:
            raise RequestError(
                Reply.HOST_UNREACHABLE, f"{target}: connection timed out"
            ) from None
        except socket.gaierror as error:
            raise RequestError(Reply.HOST_UNREACHABLE, f"{target}: {error}") from error
        except ExceptionGroup as group:
            # One error per address tried; the first is the preferred address.
            error = group.exceptions[0]
            reply = _REPLY_BY_ERRNO.get(
                getattr(error, "errno", None), Reply.GENERAL_FAILURE
            )
            raise RequestError(reply, f"{target}: {error}") from group
        except (OSError, ValueError) as error:
            # ValueError covers names that cannot be encoded for a DNS lookup.
            raise RequestError(Reply.GENERAL_FAILURE, f"{target}: {error}") from error


async def _relay(*directions: Coroutine[None, None, None]) -> None:
    """Copy both ways until both sides have finished sending or one breaks."""
    try:
        async with asyncio.TaskGroup() as group:
            for direction in directions:
                group.create_task(direction)
    except* OSError as errors:
        log.debug("relay ended: %s", errors.exceptions[0])


async def _copy(
    reader: Reader,
    writer: Writer,
    count: Callable[[int], None],
) -> None:
    while data := await reader.read(CHUNK_SIZE):
        count(len(data))
        writer.write(data)
        await writer.drain()
    # Pass on the end of this direction only; the other may still be sending.
    writer.write_eof()


def _enable_keepalive(writer: Writer, idle: int | None = None) -> None:
    """Let the OS notice peers that vanished without closing the connection.

    It starts asking after ``idle`` seconds, or its own default of often two hours.
    """
    sock = writer.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    if idle is not None and hasattr(socket, "TCP_KEEPIDLE"):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, idle)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 15)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 4)


def _format_address(address: tuple | None) -> str:
    if not address:
        return "unknown client"
    host, port = address[:2]
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
