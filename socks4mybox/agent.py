"""The agent: joins a control center, and reports to it how this proxy is doing.

It only ever connects out, and ignores everything in the answers but certificates, so a
control center can see a proxy but not change it. It runs if the settings have a control
center's address, and does nothing until there is a join code. What it says, and how, is
in docs/control-center.md. Who is who is up to identity.py.
"""

import asyncio
import contextlib
import json
import logging
import random
import ssl
import time

from . import __version__
from .identity import (
    Identity,
    IdentityError,
    JoinCode,
    KeyFolder,
    NewKey,
    trusting,
    trusting_nobody_yet,
)
from .server import Socks5Server

log = logging.getLogger(__name__)

REPORT_SECONDS = 60
# After failures it waits twice as long each time, up to this.
MOST_SECONDS = 15 * 60
# How soon it notices another address in the settings.
NOTICE_SECONDS = 2
REQUEST_TIMEOUT = 20
MAX_ANSWER = 64 * 1024


class Refused(Exception):
    """The control center answered with an error."""


class Agent:
    """Call ``run`` to start it. ``join_code`` is the text from the control center, or ""."""

    def __init__(self, proxy: Socks5Server, keys: str, join_code: str = "") -> None:
        self._proxy = proxy
        self._keys = KeyFolder(keys)
        self._join_code = join_code
        self._new_key: NewKey | None = None
        self._identity: Identity | None = None
        self._started = time.time()
        self._said = ""

    async def run(self) -> None:
        """Report until cancelled. No failure here ever stops the proxy."""
        failures = 0
        while True:
            address = self._address
            try:
                if address[0]:
                    await self._report(address)
                failures = 0
            except (IdentityError, Refused, OSError, TimeoutError, ValueError) as error:
                failures += 1
                self._say(logging.WARNING, _reason(error))
            except Exception:
                failures += 1
                log.exception("control center: unexpected error")
            await self._wait(address, failures)

    @property
    def _address(self) -> tuple[str, int]:
        settings = self._proxy.settings
        return settings.control_center_host, settings.control_center_port

    async def _wait(self, address: tuple[str, int], failures: int) -> None:
        """Until the next report is due, or the address in the settings changes."""
        seconds = min(REPORT_SECONDS * 2 ** min(failures, 10), MOST_SECONDS)
        # So that many boxes do not all come back at once after an outage.
        until = time.monotonic() + seconds * random.uniform(0.8, 1)
        while (left := until - time.monotonic()) > 0 and self._address == address:
            await asyncio.sleep(min(left, NOTICE_SECONDS))

    def _say(self, level: int, message: str) -> None:
        """Log it, unless it is what was said last."""
        if message != self._said:
            self._said = message
            log.log(level, "control center: %s", message)

    async def _report(self, address: tuple[str, int]) -> None:
        if not self._identity:
            code = JoinCode.parse(self._join_code) if self._join_code.strip() else None
            self._identity = await asyncio.to_thread(self._keys.load, code)
            if not self._identity:
                if not code:
                    self._say(logging.INFO, "waiting for a join code")
                    return
                self._identity = await self._join(address, code)
                log.info("control center: joined")
        if self._identity.ends < time.time():
            raise IdentityError("this box's certificate has expired; it needs a new join code")
        tls = await asyncio.to_thread(self._identity.tls)
        await _ask(address, tls, "POST", "/v1/report", self.status())
        self._say(logging.INFO, f"reporting to {address[0]} port {address[1]}")
        if time.time() >= self._identity.renew_from:
            # With a new key, so that a stolen one stops working too.
            key = await asyncio.to_thread(NewKey.make)
            answer = await _ask(address, tls, "POST", "/v1/renew", {"request": key.request})
            self._identity = await asyncio.to_thread(
                self._keys.renew, self._identity, key, _certificate(answer)
            )
            log.info("control center: certificate renewed")

    async def _join(self, address: tuple[str, int], code: JoinCode) -> Identity:
        answer = await _ask(address, trusting_nobody_yet(), "GET", "/v1/ca")
        authority = code.check_authority(answer.decode("ascii", "replace"))
        if not self._new_key:
            # Kept for the next try: if only the answer got lost, the control center can
            # tell by the key that it is the same box again.
            self._new_key = await asyncio.to_thread(NewKey.make)
        answer = await _ask(
            address,
            trusting(authority),
            "POST",
            "/v1/join",
            {"secret": code.secret, "request": self._new_key.request},
        )
        identity = await asyncio.to_thread(
            self._keys.save, code, authority, self._new_key, _certificate(answer)
        )
        self._new_key = None
        return identity

    def status(self) -> dict:
        """Everything the control center learns.

        Only totals: neither whom the proxy's users connect to nor who they are.
        """
        proxy = self._proxy
        return {
            "version": __version__,
            "started": int(self._started),
            "open": len(proxy.connections),
            "opened": proxy.opened,
            "sent": proxy.sent,
            "received": proxy.received,
            "users": len(proxy.user_names),
            "needs_login": proxy.needs_login,
            "local": proxy.local,
        }


async def _ask(
    address: tuple[str, int],
    tls: ssl.SSLContext,
    method: str,
    path: str,
    data: dict | None = None,
) -> bytes:
    """Send a request and return the body of the answer.

    In HTTP/1.0, in which an answer is simply all there is until the end. It ignores
    the system's proxy settings, and follows no redirects.
    """
    host, port = address
    body = b"" if data is None else json.dumps(data).encode()
    name = f"[{host}]" if ":" in host else host
    head = (
        f"{method} {path} HTTP/1.0\r\nHost: {name}:{port}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
    )
    async with asyncio.timeout(REQUEST_TIMEOUT):
        reader, writer = await asyncio.open_connection(
            host, port, ssl=tls, server_hostname=host
        )
        try:
            writer.write(head.encode() + body)
            await writer.drain()
            answer = b""
            while chunk := await reader.read(MAX_ANSWER):
                answer += chunk
                if len(answer) > MAX_ANSWER:
                    raise Refused("it sent too much")
        finally:
            with contextlib.suppress(OSError):
                writer.close()
    if not answer:
        # As when it does not accept the certificate, which TLS 1.3 finds out this late.
        raise Refused("it hung up, perhaps because it does not accept this box's certificate")
    head, _, content = answer.partition(b"\r\n\r\n")
    status = head.split(b"\r\n")[0].split(b" ")
    if len(status) < 2 or not status[0].startswith(b"HTTP/1.") or not status[1].isdigit():
        raise Refused("it did not answer in HTTP")
    if status[1] != b"200":
        raise Refused(f"it refused {path} with status {int(status[1])}")
    return content


def _certificate(answer: bytes) -> str:
    try:
        certificate = json.loads(answer)["certificate"]
    except (ValueError, KeyError, TypeError, RecursionError):
        certificate = None
    if not isinstance(certificate, str):
        raise Refused("it did not send a certificate")
    return certificate


def _reason(error: Exception) -> str:
    match error:
        case TimeoutError():
            return "no answer in time"
        case ssl.SSLCertVerificationError():
            return f"its certificate is not right: {error.verify_message}"
        case _:
            return str(error) or type(error).__name__
