"""The address the rest of the internet sees this machine at.

Only the machine's own network cards can be read here, and behind a router
those carry a private address, which says nothing about how others reach the
proxy. So the address is asked of a service outside, which sees where the
request came from. That happens only when the operator asks for it in the web
UI, and the answer is kept for a while so that a second look costs nothing.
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
KEPT_SECONDS = 300
MOST_BYTES = 100


class PublicAddress:
    """Looks the address up, and keeps the last answer for ``KEPT_SECONDS``."""

    def __init__(self, services: tuple[str, ...] = SERVICES) -> None:
        self._services = services
        self._address = ""
        self._asked = 0.0
        self._looking = asyncio.Lock()

    async def get(self, again: bool = False) -> tuple[str, float]:
        """Return the address and when it was looked up.

        Raises OSError if no service answered. With ``again``, a kept answer is
        looked up anew, which the operator may want after changing the network.
        """
        async with self._looking:
            fresh = time.time() - self._asked < KEPT_SECONDS
            if self._address and fresh and not again:
                return self._address, self._asked
            address = await asyncio.to_thread(self._look_up)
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
