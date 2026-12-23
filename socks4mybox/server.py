"""The proxy server: handshake, outgoing connection, and relaying."""

import asyncio
import errno
import hmac
import itertools
import logging
import socket
import time
from collections import deque
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, field

from . import protocol
from .gssapi_login import GssapiLogin, LoginRefused, Reader, Writer
from .protocol import Command, Method, ProtocolError, Reply, RequestError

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
    """One relayed connection. ``sent`` and ``received`` are the client's view."""

    id: int
    client: str
    user: str | None
    host: str
    port: int
    task: asyncio.Task = field(repr=False)
    started: float = field(default_factory=time.time)
    sent: int = 0
    received: int = 0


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
    """A SOCKS5 server supporting the CONNECT command.

    With neither ``users`` nor ``gssapi`` anyone may connect. Otherwise clients
    must log in, with a username and password from ``users`` or through
    ``gssapi``, whichever of the two are set.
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
            target = _format_address((host, port))
            if command != Command.CONNECT:
                raise RequestError(
                    Reply.COMMAND_NOT_SUPPORTED, f"unsupported command {command}"
                )
            upstream_reader, upstream_writer = await self._connect(host, port)
            if login is not None and self._users.get(login[0]) != login[1]:
                # Removed or given a new password since logging in.
                upstream_writer.close()
                raise RequestError(Reply.NOT_ALLOWED, "login no longer valid")
        except RequestError as error:
            log.info("%s: request failed: %s", peer, error)
            reason = error.reply.name.replace("_", " ").lower()
            self.events.append(Event("failed", peer, username, target, reason))
            writer.write(protocol.encode_reply(error.reply))
            await writer.drain()
            return

        connection = Connection(
            next(self._ids), peer, username, host, port, asyncio.current_task()
        )
        self.connections[connection.id] = connection
        self.opened += 1

        def count_sent(size: int) -> None:
            connection.sent += size
            self.sent += size

        def count_received(size: int) -> None:
            connection.received += size
            self.received += size

        try:
            # %r keeps control characters in a client-supplied name out of the log.
            log.info("%s: connected to %r port %d", peer, host, port)
            bound = upstream_writer.get_extra_info("sockname")
            writer.write(protocol.encode_reply(Reply.SUCCEEDED, *bound[:2]))
            _enable_keepalive(writer)
            _enable_keepalive(upstream_writer)
            await _relay(
                _copy(reader, upstream_writer, count_sent),
                _copy(upstream_reader, writer, count_received),
            )
        except asyncio.CancelledError:
            upstream_writer.transport.abort()
            raise
        finally:
            upstream_writer.close()
            del self.connections[connection.id]
            self.events.append(
                Event(
                    "closed",
                    peer,
                    username,
                    target,
                    sent=connection.sent,
                    received=connection.received,
                    seconds=time.time() - connection.started,
                )
            )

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


def _enable_keepalive(writer: Writer) -> None:
    """Let the OS notice peers that vanished without closing the connection."""
    sock = writer.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)


def _format_address(address: tuple | None) -> str:
    if not address:
        return "unknown client"
    host, port = address[:2]
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
