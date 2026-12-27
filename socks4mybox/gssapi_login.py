"""GSSAPI login and the protection it adds to the connection: RFC 1961.

In practice this means Kerberos. It needs the third-party ``gssapi`` package,
which is imported only when this login method is switched on.
"""

import asyncio
import enum
import struct
from collections.abc import Collection

from .protocol import ProtocolError

VERSION = 1
MAX_TOKEN = 0xFFFF


class MessageType(enum.IntEnum):
    AUTHENTICATE = 1
    PROTECTION = 2
    DATA = 3
    ABORT = 0xFF


class Protection(enum.IntEnum):
    # Not in RFC 1961, but the only level curl offers.
    NONE = 0
    INTEGRITY = 1
    CONFIDENTIALITY = 2
    # Leaves the choice for each message to the two sides.
    SELECTIVE = 3


class LoginRefused(Exception):
    """The client is told that its login failed, without the reason."""

    def __init__(self, message: str, principal: str | None = None) -> None:
        super().__init__(message)
        self.principal = principal


class ProtectionError(ConnectionError):
    """A message was cut off, altered, replayed or not protected as agreed, or
    could not be protected, such as after the ticket has expired."""


class GssapiLogin:
    """Accepts clients that hold a ticket for a key in ``keytab``.

    With ``principals`` set to None that is anyone the Kerberos realm, or a
    realm it trusts, gives a ticket to. ``allow_unprotected`` also accepts
    clients that want to log in this way but then talk in the clear.
    """

    def __init__(
        self,
        keytab: str,
        *,
        principals: Collection[str] | None = None,
        allow_unprotected: bool = False,
    ) -> None:
        try:
            import gssapi
        except ImportError as error:
            raise ValueError(
                "the gssapi package cannot be loaded; install it with: "
                f"pip install 'socks4mybox[gssapi]' ({error})"
            ) from error
        self._gssapi = gssapi
        self._principals = principals
        self._allow_unprotected = allow_unprotected
        try:
            self._credentials = gssapi.Credentials(
                usage="accept",
                mechs=[gssapi.MechType.kerberos],
                store={"keytab": keytab},
            )
        except gssapi.exceptions.GSSError as error:
            raise ValueError(f"cannot use keytab {keytab}: {error}") from error

    async def accept(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> tuple[str, "Reader", "Writer"]:
        """Log a client in; return its principal and the streams to go on with.

        Raises LoginRefused once the client has been told.
        """
        context = self._gssapi.SecurityContext(creds=self._credentials, usage="accept")
        principal = None
        try:
            answer = await self._establish_context(context, reader, writer)
            principal = str(context.initiator_name)
            if self._principals is not None and principal not in self._principals:
                raise LoginRefused("not one of the allowed principals")
            # An empty answer still tells the client that it may go on.
            writer.write(_encode_message(MessageType.AUTHENTICATE, answer))
            await writer.drain()
            level = await self._agree_protection(context, reader, writer)
        except (self._gssapi.exceptions.GSSError, LoginRefused) as error:
            writer.write(bytes([VERSION, MessageType.ABORT]))
            await writer.drain()
            raise LoginRefused(str(error), principal) from error
        if level == Protection.NONE:
            return principal, reader, writer
        encrypt = level == Protection.CONFIDENTIALITY
        gss_error = self._gssapi.exceptions.GSSError
        return (
            principal,
            ProtectedReader(reader, context, encrypt, gss_error),
            ProtectedWriter(writer, context, encrypt, gss_error),
        )

    async def _establish_context(
        self, context, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> bytes:
        """Exchange tokens until the client is known; return the last answer."""

        def step(token: bytes) -> tuple[bytes, bool]:
            answer = context.step(token)
            # Also raises the error, if any, that step() itself holds back.
            return answer or b"", context.complete

        while True:
            token = await _read_message(reader, MessageType.AUTHENTICATE)
            # Reads the keytab and writes the replay cache, so not on the loop.
            answer, complete = await asyncio.to_thread(step, token)
            if complete:
                return answer
            writer.write(_encode_message(MessageType.AUTHENTICATE, answer))
            await writer.drain()

    async def _agree_protection(
        self, context, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> Protection:
        token = await _read_message(reader, MessageType.PROTECTION)
        wanted = context.unwrap(token).message
        try:
            level = Protection(int.from_bytes(wanted) if len(wanted) == 1 else -1)
        except ValueError:
            raise LoginRefused(f"unknown protection level {wanted!r}") from None
        if level == Protection.NONE and not self._allow_unprotected:
            raise LoginRefused("client wants to continue without protection")
        if level == Protection.SELECTIVE:
            level = Protection.CONFIDENTIALITY
        answer = context.wrap(bytes([level]), False).message
        writer.write(_encode_message(MessageType.PROTECTION, answer))
        await writer.drain()
        return level


class ProtectedReader:
    """The parts of StreamReader the server uses, over wrapped messages."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        context,
        encrypted: bool,
        gss_error: type[Exception],
    ) -> None:
        self._reader = reader
        self._context = context
        self._encrypted = encrypted
        self._gss_error = gss_error
        self._buffer = bytearray()

    async def read(self, size: int) -> bytes:
        """Return up to ``size`` bytes, or b"" once the client has finished."""
        # A message may be empty, which does not mean the client has finished.
        while not self._buffer:
            if not await self._fill():
                return b""
        return self._take(size)

    async def readexactly(self, size: int) -> bytes:
        while len(self._buffer) < size:
            if not await self._fill():
                raise asyncio.IncompleteReadError(bytes(self._buffer), size)
        return self._take(size)

    def _take(self, size: int) -> bytes:
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    async def _fill(self) -> bool:
        """Unwrap one more message; return False at the end of the stream."""
        first = await self._reader.read(1)
        if not first:
            return False
        try:
            token = await _read_message(self._reader, MessageType.DATA, first)
            result = self._context.unwrap(token)
        except asyncio.IncompleteReadError:
            raise ProtectionError("connection ended inside a message") from None
        except (ProtocolError, self._gss_error) as error:
            raise ProtectionError(f"invalid message: {error}") from error
        if self._encrypted and not result.encrypted:
            raise ProtectionError("message is not encrypted")
        self._buffer += result.message
        return True


class ProtectedWriter:
    """The parts of StreamWriter the server uses, wrapping what is written."""

    def __init__(
        self,
        writer: asyncio.StreamWriter,
        context,
        encrypt: bool,
        gss_error: type[Exception],
    ) -> None:
        self._writer = writer
        self._context = context
        self._encrypt = encrypt
        self._gss_error = gss_error
        self._limit = context.get_wrap_size_limit(MAX_TOKEN, encrypt)
        self.drain = writer.drain
        self.write_eof = writer.write_eof
        self.get_extra_info = writer.get_extra_info
        self.transport = writer.transport

    def write(self, data: bytes) -> None:
        for start in range(0, len(data), self._limit):
            chunk = data[start : start + self._limit]
            try:
                result = self._context.wrap(chunk, self._encrypt)
            except self._gss_error as error:
                raise ProtectionError(f"cannot protect a message: {error}") from error
            if self._encrypt and not result.encrypted:
                raise ProtectionError("the Kerberos library did not encrypt")
            self._writer.write(_encode_message(MessageType.DATA, result.message))


type Reader = asyncio.StreamReader | ProtectedReader
type Writer = asyncio.StreamWriter | ProtectedWriter


def _encode_message(kind: MessageType, token: bytes) -> bytes:
    return struct.pack("!BBH", VERSION, kind, len(token)) + token


async def _read_message(
    reader: asyncio.StreamReader, expected: MessageType, start: bytes = b""
) -> bytes:
    """Read a message, of which ``start`` has been read already."""
    version, kind = start + await reader.readexactly(2 - len(start))
    if version != VERSION:
        raise ProtocolError(f"expected GSSAPI message version {VERSION}, got {version}")
    if kind == MessageType.ABORT:
        raise ProtocolError("client gave up the GSSAPI login")
    if kind != expected:
        raise ProtocolError(f"expected GSSAPI message type {expected}, got {kind}")
    return await reader.readexactly(int.from_bytes(await reader.readexactly(2)))
