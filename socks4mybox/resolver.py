"""Turning a requested host into addresses the client may reach."""

import asyncio
import contextlib
import functools
import ipaddress
import socket
import weakref
from concurrent.futures import ThreadPoolExecutor

from .protocol import Reply, RequestError

# Lookups cannot be interrupted, and a slow one can take half a minute. No user
# gets to fill all threads with them.
THREADS = 64
LOOKUPS_PER_USER = 8

_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")

type Address = tuple[int, str]  # the address family and the address


@functools.lru_cache(maxsize=4096)
def is_public(host: str) -> bool:
    """Whether an address is on the internet, not on this machine or its networks."""
    address = ipaddress.ip_address(host)
    if address.version == 6:
        # IPv6 addresses that stand for an IPv4 one lead wherever that leads.
        inner = address.ipv4_mapped or address.sixtofour
        if address in _NAT64 or address in _IPV4_COMPATIBLE:
            inner = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        if inner is not None:
            address = inner
    return address.is_global and not address.is_multicast


@functools.lru_cache(maxsize=4096)
def _parse(host: str) -> Address | None:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if address.version == 4:
        return socket.AF_INET, host
    # One with a "%interface" needs a lookup for the interface.
    return None if address.scope_id else (socket.AF_INET6, host)


class Resolver:
    def __init__(self, allow_private: bool) -> None:
        self._allow_private = allow_private
        self._threads = ThreadPoolExecutor(THREADS, thread_name_prefix="lookup")
        self._turns: weakref.WeakValueDictionary[str, asyncio.Semaphore] = (
            weakref.WeakValueDictionary()
        )

    def close(self) -> None:
        self._threads.shutdown(wait=False, cancel_futures=True)

    def address(self, host: str) -> Address | None:
        """Return ``host`` if it is an address, or None if it is a name.

        Raises RequestError for an address the client may not reach.
        """
        parsed = _parse(host)
        if parsed and not self._allowed(host):
            raise RequestError(Reply.NOT_ALLOWED, f"{host} is a private address")
        return parsed

    async def look_up(self, host: str, user: str) -> list[Address]:
        """Return the allowed addresses of ``host``, best first.

        ``user`` is whose share of the lookups this one counts against. Raises
        RequestError if no address is allowed, OSError if there is none, and
        ValueError for names that cannot be encoded for a DNS lookup.
        """
        if parsed := self.address(host):
            return [parsed]
        if "\0" in host:
            # The system's lookup would ignore this and the rest of the name.
            raise ValueError("null character in host name")
        turns = self._turns.setdefault(user, asyncio.Semaphore(LOOKUPS_PER_USER))
        await turns.acquire()
        loop = asyncio.get_running_loop()

        def done(_lookup) -> None:
            with contextlib.suppress(RuntimeError):  # the loop has been closed
                loop.call_soon_threadsafe(turns.release)

        lookup = self._threads.submit(
            socket.getaddrinfo, host, None, type=socket.SOCK_STREAM
        )
        # Released when the thread is free, even if nobody waits for it any more.
        lookup.add_done_callback(done)
        found = await asyncio.wrap_future(lookup)
        addresses = list(dict.fromkeys((item[0], item[4][0]) for item in found))
        allowed = [address for address in addresses if self._allowed(address[1])]
        if addresses and not allowed:
            raise RequestError(Reply.NOT_ALLOWED, f"{host!r} has a private address")
        return allowed

    def _allowed(self, host: str) -> bool:
        return self._allow_private or is_public(host)
