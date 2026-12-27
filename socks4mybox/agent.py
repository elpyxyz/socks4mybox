"""The agent: joins a control center, and reports to it how this proxy is doing.

It only ever connects out, and ignores everything in the answers but certificates and, if
the settings allow it, the few orders in orders.py. It runs if the settings have a control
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
from .database import DAYS_SHOWN, Database, day_of
from .identity import (
    Identity,
    IdentityError,
    JoinCode,
    KeyFolder,
    NewKey,
    trusting,
    trusting_nobody_yet,
)
from .logs import LogBook
from .orders import Orders
from .records import Event, format_address
from .server import Socks5Server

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
# How much of the logs it shows the control center: a preview, not all of them.
LOGS_PER_REPORT = 20
MAX_ANSWER = 64 * 1024
# The control center holds back its answer until there is an order, for about 25 seconds.
# This is the least time between two questions, in case it does not.
ASK_SECONDS = 5
MOST_ORDERS = 20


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
        orders: Orders | None = None,
        logs: LogBook | None = None,
    ) -> None:
        self._proxy = proxy
        self._orders = orders or Orders(proxy)
        # What came of the orders since the last report.
        self._done: list[dict] = []
        proxy.on_event = self._keep
        self._database = database
        self._logs = logs or LogBook()
        self._keys = KeyFolder(keys)
        self._join_code = join_code
        self._new_key: NewKey | None = None
        self._identity: Identity | None = None
        self._said: dict[str, str] = {}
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
        """Until the next report is due, or the address in the settings changes.

        Orders are carried out meanwhile, after which the next report is due at once.
        """
        seconds = min(REPORT_SECONDS * 2 ** min(failures, 10), MOST_SECONDS)
        # So that many boxes do not all come back at once after an outage.
        until = time.monotonic() + seconds * random.uniform(0.8, 1)
        asks = failures == 0
        while (left := until - time.monotonic()) > 0 and self._address == address:
            if not (asks and self._identity and self._orders.allowed):
                await asyncio.sleep(min(left, NOTICE_SECONDS))
                continue
            asked = time.monotonic()
            try:
                if await self._follow_orders(address, self._identity):
                    return
            except Exception as error:
                # Such as an older control center, which has no orders. Reports go on.
                asks = False
                self._say(logging.WARNING, f"no orders: {_reason(error)}", about="orders")
            else:
                await asyncio.sleep(max(0, asked + ASK_SECONDS - time.monotonic()))

    async def _follow_orders(self, address: tuple[str, int], identity: Identity) -> bool:
        """Ask for orders and carry them out. Return whether there were any."""
        tls = await asyncio.to_thread(identity.tls)
        answer = json.loads(await _ask(address, tls, "POST", "/v1/orders", {}))
        orders = answer.get("orders") if isinstance(answer, dict) else None
        if not isinstance(orders, list):
            raise Refused("it did not send a list of orders")
        for order in orders[:MOST_ORDERS]:
            if not isinstance(order, dict) or not isinstance(order.get("id"), int):
                raise Refused("it sent an order without a number")
            error = await self._carry_out(order.get("signed"), identity)
            self._done.append({"id": order["id"], "error": error})
        return bool(orders)

    async def _carry_out(self, signed: object, identity: Identity) -> str:
        """Return what went wrong, or ""."""
        try:
            order = await asyncio.to_thread(identity.open_order, signed)
        except IdentityError as error:
            log.warning("control center: refused an order: %s", error)
            return str(error)
        return await self._orders.carry_out(order)

    def _say(self, level: int, message: str, about: str = "reports") -> None:
        """Log it, unless it is what was said last about the same."""
        if message != self._said.get(about):
            self._said[about] = message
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
            today = day_of(time.time())
            report = await self.report()
            await _ask(address, tls, "POST", "/v1/report", report)
            # Only now, so that what a failed report had is in the next one too.
            del self._done[: len(report["done"])]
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
            signed = await asyncio.to_thread(self._identity.sign, key.request)
            answer = await _ask(address, tls, "POST", "/v1/renew", {"signed": signed})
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
        request = self._new_key.request
        joining = {"box": code.box, "request": request, "proof": code.prove(request)}
        answer = await _ask(address, trusting(authority), "POST", "/v1/join", joining)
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
            since = self._reported_day or day_of(time.time() - DAYS_SHOWN * 24 * 60 * 60)
            traffic = await asyncio.to_thread(self._database.traffic, since)
        totals = {
            "report": proxy.settings.control_center_report,
            "version": __version__,
            "started": int(proxy.started),
            "opened": proxy.opened,
            "sent": proxy.sent,
            "received": proxy.received,
            "open": len(proxy.connections),
            "user_count": len(proxy.user_names),
            "needs_login": proxy.needs_login,
            "local": proxy.local,
            "orders": proxy.settings.control_center_orders,
            "done": self._done[:MOST_ORDERS],
        }
        if self._totals_only:
            self._waiting.clear()
            return totals
        return totals | {
            "users": sorted(proxy.user_names, key=str.casefold),
            "settings": proxy.settings.to_json(),
            "connections": [c.to_json() for c in proxy.connections.values()],
            "events": [
                {"id": number, **vars(event)}
                for number, event in itertools.islice(self._waiting, EVENTS_PER_REPORT)
            ],
            "dropped": self._dropped,
            "logs": [
                {
                    "severity": entry.severity,
                    "event": entry.event,
                    "user": entry.user,
                    "time": entry.time,
                    "message": entry.message,
                }
                for entry in self._logs.preview(LOGS_PER_REPORT)
            ],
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
    head = (
        f"{method} {path} HTTP/1.0\r\nHost: {format_address(address)}\r\n"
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
    answer_head, _, content = answer.partition(b"\r\n\r\n")
    status = answer_head.split(b"\r\n")[0].split(b" ")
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
