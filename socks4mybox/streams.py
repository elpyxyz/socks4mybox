"""Connecting to an address, and copying between two connections."""

import asyncio
import contextlib
import logging
import socket
import struct
import sys
import time
from collections import Counter
from collections.abc import Callable, Coroutine

from .gssapi_login import Reader, Writer
from .resolver import Address

if sys.platform == "linux":
    import fcntl
    import termios

log = logging.getLogger(__name__)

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

_TCP_NOTSENT_LOWAT = 25  # from Linux's tcp.h; Python has no name for it


async def open_first(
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
                connecting = asyncio.open_connection(
                    waiting.pop(0), port, limit=CHUNK_SIZE // 2
                )
                attempts.add(asyncio.create_task(connecting))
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


async def relay(*directions: Coroutine[None, None, None]) -> None:
    """Copy both ways until both sides have finished sending or one breaks."""
    try:
        async with asyncio.TaskGroup() as group:
            for direction in directions:
                group.create_task(direction)
    except* OSError as errors:
        log.debug("relay ended: %s", errors.exceptions[0])


async def copy(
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


def limit_buffers(writer: asyncio.StreamWriter) -> None:
    transport = writer.transport
    # Not documented, but the only way to have asyncio read less than 256 KB at once.
    transport.max_size = CHUNK_SIZE  # type: ignore[attr-defined]
    transport.set_write_buffer_limits(high=CHUNK_SIZE)
    if sys.platform == "linux":
        with contextlib.suppress(OSError):  # the client may have gone already
            writer.get_extra_info("socket").setsockopt(
                socket.IPPROTO_TCP, _TCP_NOTSENT_LOWAT, UNSENT_IN_SYSTEM
            )


async def flush(writer: Writer) -> None:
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
            abort(writer)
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


def abort(writer: Writer) -> None:
    """Close at once and have the system drop what it still holds, too."""
    if not writer.transport.is_closing():
        with contextlib.suppress(OSError):
            writer.get_extra_info("socket").setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
            )
    writer.transport.abort()


def enable_keepalive(writer: Writer, idle: int | None = None) -> None:
    """Let the OS notice peers that vanished without closing the connection.

    It starts asking after ``idle`` seconds, or its own default of often two hours.
    """
    sock = writer.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    if idle is not None and hasattr(socket, "TCP_KEEPIDLE"):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, idle)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 15)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 4)
