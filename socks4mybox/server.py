"""The proxy server: handshake, outgoing connection, and relaying."""

import asyncio
import contextlib
import errno
import ipaddress
import itertools
import logging
import socket
import struct
import sys
import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Coroutine, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from weakref import WeakValueDictionary

from . import protocol
from .gssapi_login import GssapiLogin, LoginRefused, ProtectedWriter, Reader, Writer
from .limits import LimitReached, LoginThrottle, Queue, Shares, network
from .passwords import NOBODY, Secret
from .protocol import Command, Method, ProtocolError, Reply, RequestError
from .resolver import Address, Resolver
from .settings import Settings
from .udp import UdpRelay
from .udp_ports import UdpPorts

if sys.platform == "linux":
    import fcntl
    import termios

log = logging.getLogger(__name__)
# What the logs page calls these; see logs.py.
HANDSHAKE = {"event": "Handshake failed"}
LOGIN_REFUSED = {"event": "Login refused"}
REQUEST_FAILED = {"event": "Request failed"}
OPENED = {"event": "Connection opened"}

# How much a connection may hold in memory for a side that does not read: per
# direction about two chunks waiting to be handled and two waiting to be sent.
CHUNK_SIZE = 32 * 1024
# How much of what the system holds may be data it has not sent yet. Data on its
# way does not count, so this does not slow down distant or fast connections.
UNSENT_IN_SYSTEM = 128 * 1024
# How long a finished connection waits for a side that takes no more data.
STALLED_AFTER = 60
HAPPY_EYEBALLS_DELAY = 0.25
# A name can have any number of addresses, and each try takes a socket.
ADDRESSES_TRIED = 8
ADDRESSES_TRIED_AT_ONCE = 3
EVENTS_KEPT = 100
HANDSHAKES_PER_CLIENT = 200
HANDSHAKES_IN_TOTAL = 1000
CROWD_LOGGED_EVERY = 60
# Each takes a processor core and 16 MB while it checks a password.
PASSWORD_CHECKERS = 2

_TCP_NOTSENT_LOWAT = 25  # from Linux's tcp.h; Python has no name for it

_REPLY_BY_ERRNO = {
    errno.ECONNREFUSED: Reply.CONNECTION_REFUSED,
    errno.ENETUNREACH: Reply.NETWORK_UNREACHABLE,
    errno.EHOSTUNREACH: Reply.HOST_UNREACHABLE,
    errno.ETIMEDOUT: Reply.HOST_UNREACHABLE,
}


@dataclass
class Connection:
    """One relayed connection, or UDP relay with the destination it last sent to.

    ``sent`` and ``received`` are the client's view. ``host`` is what the client asked
    for, and ``ip`` the address that led to, or "" while that is being looked up.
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
    ip: str = ""

    @property
    def target(self) -> str:
        address = format_address((self.host, self.port)) if self.host else ""
        return f"UDP {address}".rstrip() if self.udp else address

    def to_json(self) -> dict:
        return {name: value for name, value in vars(self).items() if name != "task"}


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


@dataclass
class Usage:
    """How much a user has used the proxy."""

    opened: int = 0
    sent: int = 0
    received: int = 0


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
        self._users = (
            None
            if users is None
            else {
                name.encode(): (
                    password if isinstance(password, Secret) else Secret(password=password)
                )
                for name, password in users.items()
            }
        )
        self._gssapi = gssapi
        self.local = local
        self._handshake_timeout = handshake_timeout
        self._connect_timeout = connect_timeout
        self._udp_ports = UdpPorts(udp_ports)
        # Leave some of a fixed range of ports for others.
        self._relays_per_user = (
            sys.maxsize if udp_ports is None else max(1, len(udp_ports) // 2)
        )
        self._resolver = Resolver()
        self._wrong_logins = LoginThrottle()
        self.connections: dict[int, Connection] = {}
        self.configure(settings)
        self._password_checkers = ThreadPoolExecutor(PASSWORD_CHECKERS, "password")
        self._checking: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._handshakes = Queue()
        self._crowd_logged = float("-inf")
        self._sessions = Shares()
        self._relays = Shares()
        self._server: asyncio.Server | None = None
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
            self._serve_client, self._host, self._port, limit=CHUNK_SIZE // 2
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
        self._password_checkers.shutdown(wait=False, cancel_futures=True)

    def configure(self, settings: Settings) -> None:
        """Use other settings from now on. Open connections stay open, except those
        without a login if one is needed now.
        """
        self.settings = settings
        if self.needs_login:
            self._disconnect_user(None)
        self._wrong_logins.configure(settings.wrong_passwords)
        blocked = settings.block_networks
        if settings.udp_address and not settings.allow_private:
            # It leads to this machine, though the system may not know, as in Docker.
            own = ipaddress.ip_network(settings.udp_address.partition("%")[0])
            blocked = (*blocked, own)
        self._resolver.configure(settings.allow_private, blocked)

    @property
    def user_names(self) -> set[str]:
        return {name.decode() for name in self._users or ()}

    @property
    def needs_login(self) -> bool:
        if self._users is None and self._gssapi is None:
            return False
        anonymous = self.settings.anonymous
        return not (anonymous == "anyone" or (anonymous == "local" and self.local))

    def set_user(self, name: str, secret: Secret) -> None:
        """Add a user or change their password, ending what the old one opened."""
        self._users[name.encode()] = secret
        self._wrong_logins = LoginThrottle(self.settings.wrong_passwords)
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

    def _disconnect_user(self, name: str | None) -> None:
        for connection in self.connections.values():
            if connection.user == name:
                connection.task.cancel()

    async def _serve_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        self._clients.add(task)
        _limit_buffers(writer)
        peer = format_address(writer.get_extra_info("peername"))
        try:
            await self._run_session(reader, writer, peer)
        except asyncio.CancelledError:
            _abort(writer)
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
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> None:
        login = None
        username = None
        target = ""
        # There is no peer name if the client has gone already.
        client = network((writer.get_extra_info("peername") or ("",))[0])
        try:
            leave = asyncio.current_task().cancel
            with (
                self._handshakes.hold(client, HANDSHAKES_PER_CLIENT, leave) as crowd,
                self._handshakes.hold(None, HANDSHAKES_IN_TOTAL, leave) as total_crowd,
            ):
                if crowd or total_crowd:
                    self._log_crowd(peer)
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
                if login is not None:
                    valid = self._users.get(login[0]) is login[1]
                else:
                    valid = username is not None or not self.needs_login
                if valid:
                    return
                # The user was removed or given a new password since then, or a login
                # is needed now.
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
            log.info("%s: request failed: %s", peer, error, extra=REQUEST_FAILED)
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
        _limit_buffers(upstream_writer)
        try:
            session.check_login()
            connection = Connection(
                next(self._ids),
                peer,
                session.username,
                host,
                port,
                asyncio.current_task(),
                ip=(upstream_writer.get_extra_info("peername") or ("",))[0],
            )
            with self._track(connection):
                # %r keeps control characters in a client-supplied name out of the log.
                log.info("%s: connected to %r port %d", peer, host, port, extra=OPENED)
                bound = upstream_writer.get_extra_info("sockname")
                writer.write(protocol.encode_reply(Reply.SUCCEEDED, *bound[:2]))
                _enable_keepalive(writer)
                _enable_keepalive(upstream_writer)
                await _relay(
                    _copy(
                        session.reader,
                        upstream_writer,
                        lambda size: self._count(connection, sent=size),
                    ),
                    _copy(
                        upstream_reader,
                        writer,
                        lambda size: self._count(connection, received=size),
                    ),
                )
                # Until then it takes up memory, so it still counts as open.
                await asyncio.gather(_flush(writer), _flush(upstream_writer))
        except asyncio.CancelledError:
            _abort(upstream_writer)
            raise
        finally:
            upstream_writer.close()

    async def _serve_udp(self, session: Session, requested: tuple[str, int]) -> None:
        writer, peer, username = session.writer, session.peer, session.username
        client_host = writer.get_extra_info("peername")[0]
        connection = Connection(
            next(self._ids), peer, username, "", 0, asyncio.current_task(), udp=True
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
                extra=REQUEST_FAILED,
            )
            self._add(
                Event("failed", peer, username, "UDP", "UDP port used by someone else")
            )
            writer.close()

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
                log.info("%s: relaying UDP on port %d", peer, relay.port, extra=OPENED)
                address = self.settings.udp_address or local[0]
                writer.write(protocol.encode_reply(Reply.SUCCEEDED, address, relay.port))
                # A vanished client would otherwise keep its port for hours.
                _enable_keepalive(writer, idle=60)
                # The relay lasts as long as this connection, which carries no more.
                while await session.reader.read(CHUNK_SIZE):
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

    async def _choose_method(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> Method | None:
        """Tell the client which method to use, if it offers one we accept."""
        accepted = []
        if self._gssapi is not None:
            accepted.append(Method.GSSAPI)
        # Without users it can only fail, so rather not if there is another way.
        if self._users or (self._users is not None and self.needs_login):
            accepted.append(Method.PASSWORD)
        # Last, as programs that have a login mostly offer to go without it too.
        if not self.needs_login:
            accepted.append(Method.NO_AUTH)
        offered = await protocol.read_methods(reader)
        for method in accepted:
            if method in offered:
                writer.write(bytes([protocol.VERSION, method]))
                await writer.drain()
                return method
        log.info(
            "%s: offered no acceptable authentication method", peer, extra=LOGIN_REFUSED
        )
        self._add(Event("login", peer, detail="did not offer a login"))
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
            log.warning(
                "%s: GSSAPI login failed for %r: %s",
                peer,
                error.principal,
                error,
                extra=LOGIN_REFUSED | {"private": True},
            )
            self._add(
                Event("login", peer, error.principal, detail="GSSAPI login refused")
            )
            return None

    async def _log_in(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> tuple[bytes, Secret] | None:
        """Return the username and what its password matched, if the login is valid."""
        username, password = await protocol.read_login(reader)
        client = writer.get_extra_info("peername")[0]
        secret = self._users.get(username)
        blocked = self._wrong_logins.refuses(client, username, password)
        accepted = (
            secret is not None and not blocked and secret.matches_known(password)
        )
        if not accepted:
            # One at a time per client, so that guessing does not hold up the others.
            lock = self._checking.setdefault(network(client), asyncio.Lock())
            async with lock:
                # Again, as guesses sent all at once have been counted since.
                blocked = self._wrong_logins.refuses(client, username, password)
                # Check for unknown users too, so timing does not reveal who exists.
                known = NOBODY if secret is None or blocked else secret
                accepted = await self._matches(known, password)
                # Counted by name too: others behind the same address keep their access.
                if not accepted and not blocked and username in self._users:
                    self._wrong_logins.failed(client, username, password)
        writer.write(bytes([protocol.LOGIN_VERSION, 0 if accepted else 1]))
        await writer.drain()
        if not accepted:
            detail = "too many wrong logins" if blocked else "wrong login"
            name = username.decode(errors="replace")
            log.warning(
                "%s: login failed for %r: %s",
                peer,
                name,
                detail,
                # The name can be anything, such as a password typed in the wrong place.
                extra=LOGIN_REFUSED | {"private": username not in self._users},
            )
            self._add(Event("login", peer, name, detail=detail))
        return (username, secret) if accepted else None

    async def _matches(self, secret: Secret, password: bytes) -> bool:
        # A program that opens many connections at once needs only one slow check.
        if secret.matches_known(password):
            return True
        return await asyncio.get_running_loop().run_in_executor(
            self._password_checkers, secret.matches, password
        )

    async def _connect(
        self, host: str, port: int, owner: str
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        target = f"{host!r} port {port}"
        try:
            async with asyncio.timeout(self._connect_timeout):
                addresses = await self._resolver.look_up(host, owner)
                # By address, so that no second lookup can lead elsewhere.
                return await _open_first(addresses, port)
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


async def _open_first(
    addresses: list[Address], port: int
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Connect to the first address that answers ("happy eyeballs", RFC 8305).

    Each next one gets a try when those before failed or are slow. Raises the
    error of the first one that failed if none answers.
    """
    # Alternate between IPv6 and IPv4, in case one of them does not work here.
    seen: Counter[int] = Counter()
    turns = []
    for family, address in addresses:
        turns.append((seen[family], address))
        seen[family] += 1
    waiting = [address for _, address in sorted(turns, key=lambda turn: turn[0])]
    del waiting[ADDRESSES_TRIED:]

    attempts: set[asyncio.Task] = set()
    first_error = None
    try:
        while waiting or attempts:
            if waiting and len(attempts) < ADDRESSES_TRIED_AT_ONCE:
                attempt = asyncio.open_connection(
                    waiting.pop(0), port, limit=CHUNK_SIZE // 2
                )
                attempts.add(asyncio.create_task(attempt))
            more = waiting and len(attempts) < ADDRESSES_TRIED_AT_ONCE
            done, _ = await asyncio.wait(
                attempts,
                timeout=HAPPY_EYEBALLS_DELAY if more else None,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for attempt in done:
                attempts.remove(attempt)
                if attempt.exception() is None:
                    return attempt.result()
                first_error = first_error or attempt.exception()
        raise first_error or OSError("no usable address")
    finally:
        for attempt in attempts:
            attempt.cancel()
            attempt.add_done_callback(_close_unused)


def _close_unused(attempt: asyncio.Task) -> None:
    """Close a connection that was made too late to be needed."""
    if not attempt.cancelled() and attempt.exception() is None:
        attempt.result()[1].close()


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


def _limit_buffers(writer: asyncio.StreamWriter) -> None:
    transport = writer.transport
    # Not documented, but the only way to have asyncio read less than 256 KB at once.
    transport.max_size = CHUNK_SIZE
    transport.set_write_buffer_limits(high=CHUNK_SIZE)
    if sys.platform == "linux":
        with contextlib.suppress(OSError):  # the client may have gone already
            writer.get_extra_info("socket").setsockopt(
                socket.IPPROTO_TCP, _TCP_NOTSENT_LOWAT, UNSENT_IN_SYSTEM
            )


async def _flush(writer: Writer) -> None:
    """Wait until the other side has everything, or has stopped taking it."""
    left = _undelivered(writer)
    moved = time.monotonic()
    pause = 0.01
    while left:
        await asyncio.sleep(pause)
        pause = min(pause * 2, 1)
        before, left = left, _undelivered(writer)
        if left != before:
            moved = time.monotonic()
        elif time.monotonic() - moved >= STALLED_AFTER:
            _abort(writer)
            return


def _undelivered(writer: Writer) -> int:
    """How many bytes the other side has not confirmed, or 0 if it is gone."""
    transport = writer.transport
    if transport.is_closing():
        return 0
    size = transport.get_write_buffer_size()
    # What the system still holds. Only Linux tells it this way.
    if sys.platform == "linux":
        with contextlib.suppress(OSError):
            answer = fcntl.ioctl(
                writer.get_extra_info("socket").fileno(), termios.TIOCOUTQ, bytes(4)
            )
            size += struct.unpack("i", answer)[0]
    return size


def _abort(writer: Writer) -> None:
    """Close at once and have the system drop what it still holds, too."""
    if not writer.transport.is_closing():
        with contextlib.suppress(OSError):
            writer.get_extra_info("socket").setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
            )
    writer.transport.abort()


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


def format_address(address: tuple | None) -> str:
    if not address:
        return "unknown client"
    host, port = address[:2]
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
