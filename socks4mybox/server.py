"""The proxy server: request, outgoing connection, and relaying."""

import asyncio
import contextlib
import errno
import ipaddress
import itertools
import logging
import socket
import sys
import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from . import protocol, streams
from .gssapi_login import GssapiLogin, ProtectedWriter, Reader, Writer
from .limits import LimitReached, Queue, Shares, network
from .logins import Logins
from .passwords import Secret
from .protocol import Command, ProtocolError, Reply, RequestError
from .records import Connection, Event, Usage, format_address
from .resolver import Resolver
from .settings import Settings
from .udp import UdpRelay
from .udp_ports import UdpPorts

log = logging.getLogger(__name__)
# What the logs page calls these; see logs.py.
HANDSHAKE = {"event": "Handshake failed"}
REQUEST_FAILED = {"event": "Request failed"}
OPENED = {"event": "Connection opened"}

EVENTS_KEPT = 100
HANDSHAKES_PER_CLIENT = 200
HANDSHAKES_IN_TOTAL = 1000
CROWD_LOGGED_EVERY = 60

_REPLY_BY_ERRNO: dict[int | None, Reply] = {
    errno.ECONNREFUSED: Reply.CONNECTION_REFUSED,
    errno.ENETUNREACH: Reply.NETWORK_UNREACHABLE,
    errno.EHOSTUNREACH: Reply.HOST_UNREACHABLE,
    errno.ETIMEDOUT: Reply.HOST_UNREACHABLE,
}


@dataclass(frozen=True)
class Session:
    """A client that got past the login, if it needed one."""

    reader: Reader
    writer: Writer
    peer: str
    username: str | None
    # Whose limits it counts towards: the user, or the client's network without one.
    owner: str
    # Raises RequestError if the login has become invalid since.
    check_login: Callable[[], None]


class Socks5Server:
    """A SOCKS5 server supporting the CONNECT and UDP ASSOCIATE commands.

    With neither ``users`` nor ``gssapi`` anyone may connect. Otherwise clients can
    log in, with a username and password from ``users`` or through ``gssapi``,
    whichever of the two are set. Whether they must is up to ``anonymous`` of the
    settings, and ``local``: whether only this machine can reach the server. A
    password can be given as it is, or as a ``Secret``.

    Each UDP relay listens on a port of its own: one of ``udp_ports``, or any free
    port. Clients are told to send to ``udp_address`` of the settings, by default the
    address they reached the server on, which is wrong for them if there is a NAT in
    between.

    ``settings`` can be replaced later with ``configure``. Clients can reach public
    internet addresses only, unless ``allow_private``, and never ``block_networks``.
    Without logins, a "user" is whoever shares an address. The limit in total is there
    because several users could fill the memory together: if both sides of 750
    connections stop reading, they take about 400 of the 512 MB the container may use.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 1080,
        *,
        users: Mapping[str, str | Secret] | None = None,
        gssapi: GssapiLogin | None = None,
        local: bool = False,
        handshake_timeout: float = 10,
        connect_timeout: float = 10,
        udp_ports: Sequence[int] | None = None,
        settings: Settings = Settings(),
    ) -> None:
        self._host = host
        self._port = port
        self._logins = Logins(users, gssapi, self._add)
        self.local = local
        self._handshake_timeout = handshake_timeout
        self._connect_timeout = connect_timeout
        self._udp_ports = UdpPorts(udp_ports)
        # Leave some of a fixed range of ports for others.
        self._relays_per_user = (
            sys.maxsize if udp_ports is None else max(1, len(udp_ports) // 2)
        )
        self._resolver = Resolver()
        self.connections: dict[int, Connection] = {}
        self.configure(settings)
        self._handshakes = Queue()
        self._crowd_logged = float("-inf")
        self._sessions = Shares()
        self._relays = Shares()
        self._server: asyncio.Server  # there once it has started
        self._clients: set[asyncio.Task] = set()
        self._ids = itertools.count(1)
        self.events: deque[Event] = deque(maxlen=EVENTS_KEPT)
        # Also gets every event, for who needs more than the latest ones.
        self.on_event: Callable[[Event], None] = lambda event: None
        self.started = time.time()
        self.opened = 0
        self.sent = 0
        self.received = 0
        # By user, since whoever keeps count last replaced it.
        self.usage: defaultdict[str | None, Usage] = defaultdict(Usage)

    @property
    def addresses(self) -> list[tuple]:
        """The socket addresses the server is listening on."""
        return [sock.getsockname() for sock in self._server.sockets]

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._serve_client, self._host, self._port, limit=streams.CHUNK_SIZE // 2
        )
        self._udp_ports.watch(
            (sock.family, sock.getsockname()) for sock in self._server.sockets
        )

    async def close(self) -> None:
        """Stop listening and end every open connection."""
        self._server.close()
        clients = list(self._clients)
        for task in clients:
            task.cancel()
        await asyncio.gather(*clients, return_exceptions=True)
        self._udp_ports.close()
        self._resolver.close()
        self._logins.close()

    def configure(self, settings: Settings) -> None:
        """Use other settings from now on. Open connections stay open, except those
        without a login if one is needed now.
        """
        self.settings = settings
        if self.needs_login:
            self._disconnect_user(None)
        self._logins.configure(settings.wrong_passwords)
        blocked = settings.block_networks
        if settings.udp_address and not settings.allow_private:
            # It leads to this machine, though the system may not know, as in Docker.
            own = ipaddress.ip_network(settings.udp_address.partition("%")[0])
            blocked = (*blocked, own)
        self._resolver.configure(settings.allow_private, blocked)

    @property
    def user_names(self) -> set[str]:
        return self._logins.user_names

    @property
    def needs_login(self) -> bool:
        if not self._logins.in_use:
            return False
        anonymous = self.settings.anonymous
        return not (anonymous == "anyone" or (anonymous == "local" and self.local))

    def set_user(self, name: str, secret: Secret) -> None:
        """Add a user or change their password, ending what the old one opened."""
        self._logins.set_user(name, secret)
        self._disconnect_user(name)

    def remove_user(self, name: str) -> None:
        self._logins.remove_user(name)
        self._disconnect_user(name)

    def disconnect(self, connection_id: int) -> Connection | None:
        """End one connection and return it, if it was still open."""
        connection = self.connections.get(connection_id)
        if connection is not None:
            connection.task.cancel()
        return connection

    def _disconnect_user(self, name: str | None) -> None:
        for connection in self.connections.values():
            if connection.user == name:
                connection.task.cancel()

    async def _serve_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = _this_task()
        self._clients.add(task)
        streams.limit_buffers(writer)
        peer = format_address(writer.get_extra_info("peername"))
        try:
            await self._run_session(reader, writer, peer)
        except asyncio.CancelledError:
            streams.abort(writer)
            raise
        except TimeoutError:
            log.info("%s: handshake timed out", peer, extra=HANDSHAKE)
        except ProtocolError as error:
            log.info("%s: not a valid SOCKS5 client: %s", peer, error, extra=HANDSHAKE)
        except (asyncio.IncompleteReadError, OSError) as error:
            log.debug("%s: connection lost: %s", peer, error)
        except Exception:
            log.exception("%s: unexpected error", peer, extra={"event": "Unexpected error"})
        finally:
            self._clients.discard(task)
            writer.close()

    async def _run_session(
        self, raw_reader: asyncio.StreamReader, raw_writer: asyncio.StreamWriter, peer: str
    ) -> None:
        reader: Reader = raw_reader
        writer: Writer = raw_writer  # both until the login agrees on others
        username = None
        target = ""
        # There is no peer name if the client has gone already.
        client = network((writer.get_extra_info("peername") or ("",))[0])
        try:
            leave = _this_task().cancel
            with (
                self._handshakes.hold(client, HANDSHAKES_PER_CLIENT, leave) as crowd,
                self._handshakes.hold(None, HANDSHAKES_IN_TOTAL, leave) as total_crowd,
            ):
                if crowd or total_crowd:
                    self._log_crowd(peer)
                async with asyncio.timeout(self._handshake_timeout):
                    login = await self._logins.log_in(
                        raw_reader, raw_writer, peer, self.needs_login
                    )
                    if login is None:
                        return
                    reader, writer, username = login.reader, login.writer, login.username
                    command, host, port = await protocol.read_request(reader)
            if command == Command.CONNECT:
                target = format_address((host, port))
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
                if not self._logins.is_valid(login, self.needs_login):
                    raise RequestError(Reply.NOT_ALLOWED, "login no longer valid")

            owner = client if username is None else username
            session = Session(reader, writer, peer, username, owner, check_login)
            try:
                with (
                    self._sessions.hold(owner, self.settings.connections_per_user),
                    self._sessions.hold(None, self.settings.connections_in_total),
                ):
                    if command == Command.UDP_ASSOCIATE:
                        with self._relays.hold(owner, self._relays_per_user):
                            await self._serve_udp(session, (host, port))
                    else:
                        await self._serve_connect(session, host, port)
            except LimitReached:
                raise RequestError(
                    Reply.GENERAL_FAILURE,
                    f"too many connections open, by {owner!r} or by all users",
                ) from None
        except RequestError as error:
            log.info(
                "%s: request failed: %s",
                peer,
                error,
                extra=REQUEST_FAILED | {"user": username},
            )
            reason = error.reason.name.replace("_", " ").lower()
            self._add(Event("failed", peer, username, target, reason))
            writer.write(protocol.encode_reply(error.reply))
            await writer.drain()

    def _log_crowd(self, peer: str) -> None:
        now = time.monotonic()
        if now - self._crowd_logged >= CROWD_LOGGED_EVERY:
            self._crowd_logged = now
            log.warning(
                "%s: too many clients that do not log in; closing the oldest",
                peer,
                extra={"event": "Too many clients"},
            )

    async def _serve_connect(self, session: Session, host: str, port: int) -> None:
        writer, peer = session.writer, session.peer
        upstream_reader, upstream_writer = await self._connect(host, port, session.owner)
        streams.limit_buffers(upstream_writer)
        try:
            session.check_login()
            connection = Connection(
                next(self._ids),
                peer,
                session.username,
                host,
                port,
                _this_task(),
                ip=(upstream_writer.get_extra_info("peername") or ("",))[0],
            )
            with self._track(connection):
                # %r keeps control characters in a client-supplied name out of the log.
                log.info(
                    "%s: connected to %r port %d",
                    peer,
                    host,
                    port,
                    extra=OPENED | {"user": session.username},
                )
                bound = upstream_writer.get_extra_info("sockname")
                writer.write(protocol.encode_reply(Reply.SUCCEEDED, *bound[:2]))
                streams.enable_keepalive(writer)
                streams.enable_keepalive(upstream_writer)
                await streams.relay(
                    streams.copy(
                        session.reader,
                        upstream_writer,
                        lambda size: self._count(connection, sent=size),
                    ),
                    streams.copy(
                        upstream_reader,
                        writer,
                        lambda size: self._count(connection, received=size),
                    ),
                )
                # Until then it takes up memory, so it still counts as open.
                await asyncio.gather(streams.flush(writer), streams.flush(upstream_writer))
        except asyncio.CancelledError:
            streams.abort(upstream_writer)
            raise
        finally:
            upstream_writer.close()

    async def _serve_udp(self, session: Session, requested: tuple[str, int]) -> None:
        writer, peer, username = session.writer, session.peer, session.username
        client_host = writer.get_extra_info("peername")[0]
        connection = Connection(
            next(self._ids), peer, username, "", 0, _this_task(), udp=True
        )

        def count_sent(size: int, host: str, port: int, ip: str) -> None:
            if ip or host != connection.host:
                connection.ip = ip
            connection.host, connection.port = host, port
            self._count(connection, sent=size)

        def end_disputed() -> None:
            log.warning(
                "%s: UDP port %d used by someone else",
                peer,
                relay.port,
                extra=REQUEST_FAILED | {"user": username},
            )
            self._add(
                Event("failed", peer, username, "UDP", "UDP port used by someone else")
            )
            writer.transport.close()

        relay = UdpRelay(
            client_host,
            requested,
            self._udp_ports,
            self._resolver,
            session.owner,
            count_sent,
            lambda size: self._count(connection, received=size),
            end_disputed,
        )
        local = writer.get_extra_info("sockname")
        try:
            family = writer.get_extra_info("socket").family
            await relay.open(family, local)
            session.check_login()
            with self._track(connection):
                log.info(
                    "%s: relaying UDP on port %d",
                    peer,
                    relay.port,
                    extra=OPENED | {"user": username},
                )
                address = self.settings.udp_address or local[0]
                writer.write(protocol.encode_reply(Reply.SUCCEEDED, address, relay.port))
                # A vanished client would otherwise keep its port for hours.
                streams.enable_keepalive(writer, idle=60)
                # The relay lasts as long as this connection, which carries no more.
                while await session.reader.read(streams.CHUNK_SIZE):
                    pass
        finally:
            relay.close()

    @contextlib.contextmanager
    def _track(self, connection: Connection) -> Iterator[None]:
        """List a connection as open, and afterwards as closed."""
        self.connections[connection.id] = connection
        self.opened += 1
        self.usage[connection.user].opened += 1
        try:
            yield
        finally:
            del self.connections[connection.id]
            self._add(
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

    def _add(self, event: Event) -> None:
        self.events.append(event)
        self.on_event(event)

    def _count(self, connection: Connection, sent: int = 0, received: int = 0) -> None:
        connection.sent += sent
        connection.received += received
        self.sent += sent
        self.received += received
        usage = self.usage[connection.user]
        usage.sent += sent
        usage.received += received

    async def _connect(
        self, host: str, port: int, owner: str
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        target = f"{host!r} port {port}"
        try:
            async with asyncio.timeout(self._connect_timeout):
                addresses = await self._resolver.look_up(host, owner)
                # By address, so that no second lookup can lead elsewhere.
                return await streams.open_first(addresses, port)
        except TimeoutError:
            raise RequestError(
                Reply.HOST_UNREACHABLE, f"{target}: connection timed out"
            ) from None
        except socket.gaierror as error:
            raise RequestError(Reply.HOST_UNREACHABLE, f"{target}: {error}") from error
        except (OSError, ValueError) as error:
            # ValueError covers names that cannot be encoded for a DNS lookup.
            reply = _REPLY_BY_ERRNO.get(
                getattr(error, "errno", None), Reply.GENERAL_FAILURE
            )
            raise RequestError(reply, f"{target}: {error}") from error


def _this_task() -> asyncio.Task:
    task = asyncio.current_task()
    assert task  # there is one wherever something can be awaited
    return task
