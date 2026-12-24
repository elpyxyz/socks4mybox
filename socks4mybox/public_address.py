"""The address the rest of the internet sees this machine at.

Only the machine's own network cards can be read here, and behind a router
those carry a private address, which says nothing about how others reach the
proxy. So the address is asked of a service outside, which sees where the
request came from. That happens while a web UI is open, every half hour, and
whenever the operator asks for it there, so nobody outside hears from a proxy
whose web UI nobody looks at.
"""

import asyncio
import ipaddress
import logging
import time
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

# Plain-text services, each answering with the address and nothing else. Several,
# because any one of them can be down or blocked.
SERVICES = (
    "https://api.ipify.org",
    "https://ifconfig.me/ip",
    "https://icanhazip.com",
)
TIMEOUT = 5
KEPT_SECONDS = 30 * 60
MOST_BYTES = 100


class PublicAddress:
    """Looks the address up, and keeps the last answer for ``KEPT_SECONDS``."""

    def __init__(self, services: tuple[str, ...] = SERVICES) -> None:
        self._services = services
        self._address = ""
        self._asked = 0.0
        self._tried = 0.0  # also when no service answered
        self.failed = False  # whether that was so the last time
        self._looking = asyncio.Lock()
        self._in_background: asyncio.Task | None = None

    @property
    def known(self) -> str:
        """The address of the last lookup, or "" if there has been none."""
        return self._address

    def keep_fresh(self) -> None:
        """Look the address up, unless that is going on or was tried lately.

        It returns at once; the answer lands in ``known``. Call it when the web
        UI asks for the state, so only an open web UI asks anyone outside.
        """
        if self._in_background and not self._in_background.done():
            return
        if time.time() - self._tried < KEPT_SECONDS:
            return
        self._in_background = asyncio.create_task(self._quietly())

    def stop(self) -> None:
        """Give up a lookup that is still going on."""
        if self._in_background:
            self._in_background.cancel()

    async def _quietly(self) -> None:
        try:
            await self.get()
        except OSError as error:
            log.info("cannot find the public address: %s", error)

    async def get(self, again: bool = False) -> tuple[str, float]:
        """Return the address and when it was looked up.

        Raises OSError if no service answered. With ``again``, a kept answer is
        looked up anew, which the operator may want after changing the network.
        """
        async with self._looking:
            fresh = time.time() - self._asked < KEPT_SECONDS
            if self._address and fresh and not again:
                return self._address, self._asked
            self._tried = time.time()
            try:
                address = await asyncio.to_thread(self._look_up)
            except OSError:
                self.failed = True
                raise
            self.failed = False
            self._address, self._asked = address, time.time()
            return self._address, self._asked

    def _look_up(self) -> str:
        last: OSError | None = None
        for service in self._services:
            try:
                return _ask(service)
            except (OSError, ValueError) as error:
                log.debug("no address from %s: %s", service, error)
                last = error if isinstance(error, OSError) else OSError(str(error))
        raise last or OSError("no service to ask")


def _ask(service: str) -> str:
    request = urllib.request.Request(service, headers={"User-Agent": "curl/8"})
    # No proxy from the environment: the answer has to be this machine's own.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=TIMEOUT) as answer:
        text = answer.read(MOST_BYTES).decode("ascii", "replace").strip()
    # An error page, or a service that has turned into something else.
    return str(ipaddress.ip_address(text))
