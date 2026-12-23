"""The proxy server: handshake, outgoing connection, and relaying."""

import asyncio
import errno
import hmac
import logging
import socket
from collections.abc import Mapping

from . import protocol
from .protocol import Command, Method, ProtocolError, Reply, RequestError

log = logging.getLogger(__name__)

CHUNK_SIZE = 64 * 1024
HAPPY_EYEBALLS_DELAY = 0.25

_REPLY_BY_ERRNO = {
    errno.ECONNREFUSED: Reply.CONNECTION_REFUSED,
    errno.ENETUNREACH: Reply.NETWORK_UNREACHABLE,
    errno.EHOSTUNREACH: Reply.HOST_UNREACHABLE,
    errno.ETIMEDOUT: Reply.HOST_UNREACHABLE,
}


class Socks5Server:
    """A SOCKS5 server supporting the CONNECT command.

    With ``users`` set to None anyone may connect. Otherwise clients must log
    in with a username and password from that mapping.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 1080,
        *,
        users: Mapping[str, str] | None = None,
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
        self._handshake_timeout = handshake_timeout
        self._connect_timeout = connect_timeout
        self._server: asyncio.Server | None = None
        self._clients: set[asyncio.Task] = set()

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
        try:
            async with asyncio.timeout(self._handshake_timeout):
                if not await self._authenticate(reader, writer, peer):
                    return
                command, host, port = await protocol.read_request(reader)
            if command != Command.CONNECT:
                raise RequestError(
                    Reply.COMMAND_NOT_SUPPORTED, f"unsupported command {command}"
                )
            upstream_reader, upstream_writer = await self._connect(host, port)
        except RequestError as error:
            log.info("%s: request failed: %s", peer, error)
            writer.write(protocol.encode_reply(error.reply))
            await writer.drain()
            return

        try:
            # %r keeps control characters in a client-supplied name out of the log.
            log.info("%s: connected to %r port %d", peer, host, port)
            bound = upstream_writer.get_extra_info("sockname")
            writer.write(protocol.encode_reply(Reply.SUCCEEDED, *bound[:2]))
            _enable_keepalive(writer)
            _enable_keepalive(upstream_writer)
            await _relay(reader, writer, upstream_reader, upstream_writer)
        except asyncio.CancelledError:
            upstream_writer.transport.abort()
            raise
        finally:
            upstream_writer.close()

    async def _authenticate(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> bool:
        wanted = Method.NO_AUTH if self._users is None else Method.PASSWORD
        if wanted not in await protocol.read_methods(reader):
            log.info("%s: offered no acceptable authentication method", peer)
            writer.write(bytes([protocol.VERSION, Method.NONE_ACCEPTABLE]))
            await writer.drain()
            return False
        writer.write(bytes([protocol.VERSION, wanted]))
        await writer.drain()
        if wanted == Method.NO_AUTH:
            return True

        username, password = await protocol.read_login(reader)
        expected = self._users.get(username)
        # Compare for unknown users too, so timing does not reveal who exists.
        matches = hmac.compare_digest(password, expected or b"")
        accepted = expected is not None and matches
        writer.write(bytes([protocol.LOGIN_VERSION, 0 if accepted else 1]))
        await writer.drain()
        if not accepted:
            log.warning("%s: login failed for %r", peer, username)
        return accepted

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


async def _relay(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
) -> None:
    """Copy both ways until both sides have finished sending or one breaks."""
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(_copy(client_reader, upstream_writer))
            group.create_task(_copy(upstream_reader, client_writer))
    except* OSError as errors:
        log.debug("relay ended: %s", errors.exceptions[0])


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(CHUNK_SIZE):
        writer.write(data)
        await writer.drain()
    # Pass on the end of this direction only; the other may still be sending.
    writer.write_eof()


def _enable_keepalive(writer: asyncio.StreamWriter) -> None:
    """Let the OS notice peers that vanished without closing the connection."""
    sock = writer.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)


def _format_address(address: tuple | None) -> str:
    if not address:
        return "unknown client"
    host, port = address[:2]
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
