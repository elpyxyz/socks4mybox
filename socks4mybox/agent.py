"""The agent: joins a control center, and reports to it how this proxy is doing.

It only ever connects out, and ignores everything in the answers but certificates, so a
control center can see a proxy but not change it. It runs if the settings have a control
center's address, and does nothing until there is a join code. What it says, and how, is
in docs/control-center.md. Who is who is up to identity.py.
"""

import asyncio
import contextlib
import dataclasses
import itertools
import json
import logging
import random
import sqlite3
import ssl
import time
from collections import deque

from . import __version__
from .database import DAYS_SHOWN, Database
from .identity import (
    Identity,
    IdentityError,
    JoinCode,
    KeyFolder,
    NewKey,
    trusting,
    trusting_nobody_yet,
)
from .server import Event, Socks5Server

log = logging.getLogger(__name__)

REPORT_SECONDS = 60
# After failures it waits twice as long each time, up to this.
MOST_SECONDS = 15 * 60
# How soon it notices another address in the settings.
NOTICE_SECONDS = 2
# Long enough for a big report over a slow line.
REQUEST_TIMEOUT = 60
# For what happened since the last report, while the proxy stops.
LAST_TIMEOUT = 5
# Events wait here until the control center has them. At most about 10 MB.
EVENTS_WAITING = 10_000
EVENTS_PER_REPORT = 2000
MAX_ANSWER = 64 * 1024


class Refused(Exception):
    """The control center answered with an error."""


class Agent:
    """Call ``run`` to start it. ``join_code`` is the text from the control center, or ""."""

    def __init__(
        self,
        proxy: Socks5Server,
        keys: str,
        join_code: str = "",
        database: Database | None = None,
    ) -> None:
        self._proxy = proxy
        proxy.on_event = self._keep
        self._database = database
        self._keys = KeyFolder(keys)
        self._join_code = join_code
        self._new_key: NewKey | None = None
        self._identity: Identity | None = None
        self._started = time.time()
        self._said = ""
        self._waiting: deque[tuple[int, Event]] = deque()
        self._event_ids = itertools.count(1)
        self._dropped = 0
        # The day of the last report, from which on traffic may have changed since.
        self._reported_day = ""

    def _keep(self, event: Event) -> None:
        number = next(self._event_ids)
        if not self._address[0] or self._totals_only:
            self._waiting.clear()
            return
        if event.kind == "login" and event.user not in self._proxy.user_names:
            # It can be anything, such as a password typed in the wrong place.
            event = dataclasses.replace(event, user=None)
        if len(self._waiting) >= EVENTS_WAITING:
            self._waiting.popleft()
            self._dropped += 1
        self._waiting.append((number, event))

    async def run(self) -> None:
        """Report until cancelled. No failure here ever stops the proxy."""
        failures = 0
        while True:
            address = self._address
            try:
                if address[0]:
                    await self._report(address)
                failures = 0
            except (IdentityError, Refused, OSError, ValueError, sqlite3.Error) as error:
                failures += 1
                self._say(logging.WARNING, _reason(error))
            except Exception:
                failures += 1
                log.exception("control center: unexpected error")
            await self._wait(address, failures)

    async def finish(self) -> None:
        """Send the rest once the proxy has ended its connections, if that is quick."""
        if not self._identity or not self._address[0]:
            return
        try:
            async with asyncio.timeout(LAST_TIMEOUT):
                await self._report(self._address)
        except Exception as error:
            log.warning("control center: no last report: %s", _reason(error))

    @property
    def _address(self) -> tuple[str, int]:
        settings = self._proxy.settings
        return settings.control_center_host, settings.control_center_port

    @property
    def _totals_only(self) -> bool:
        return self._proxy.settings.control_center_report == "totals"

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
        while True:
            today = _day(time.time())
            report = await self.report()
            await _ask(address, tls, "POST", "/v1/report", report)
            # Only now, so that what a failed report had is in the next one too.
            if "traffic" in report:
                self._reported_day = today
            sent = report.get("events", [])
            while sent and self._waiting and self._waiting[0][0] <= sent[-1]["id"]:
                self._waiting.popleft()
            if len(sent) < EVENTS_PER_REPORT:
                break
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

    async def report(self) -> dict:
        """Everything the control center learns: what the web UI shows, but no secrets.

        If the settings say so, only the totals: nothing about any one user. Passwords,
        their hashes, keys and codes must never be in here.
        """
        proxy = self._proxy
        traffic = []
        if self._database and not self._totals_only:
            since = self._reported_day or _day(time.time() - DAYS_SHOWN * 24 * 60 * 60)
            traffic = await asyncio.to_thread(self._database.traffic, since)
        totals = {
            "report": proxy.settings.control_center_report,
            "version": __version__,
            "started": int(self._started),
            "opened": proxy.opened,
            "sent": proxy.sent,
            "received": proxy.received,
            "open": len(proxy.connections),
            "user_count": len(proxy.user_names),
            "needs_login": proxy.needs_login,
            "local": proxy.local,
        }
        if self._totals_only:
            self._waiting.clear()
            return totals
        return totals | {
            "users": sorted(proxy.user_names, key=str.casefold),
            "settings": proxy.settings.to_json(),
            "connections": [c.to_json() for c in proxy.connections.values()],
            "events": [
                {"id": number, **dataclasses.asdict(event)}
                for number, event in itertools.islice(self._waiting, EVENTS_PER_REPORT)
            ],
            "dropped": self._dropped,
            "traffic": [
                {
                    "day": day,
                    "user": user or None,
                    "opened": opened,
                    "sent": sent,
                    "received": received,
                }
                for day, user, opened, sent, received in traffic
            ],
        }


def _day(when: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(when))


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
