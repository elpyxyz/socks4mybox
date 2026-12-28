"""The agent: joins a control center, and reports to it how this proxy is doing.

It only ever connects out, and ignores everything in the answers but certificates, its
place in the WireGuard network and, if the settings allow it, the few orders in orders.py.
Commands for the whole machine it only passes on, see machine.py.
It runs if the settings have a control center's address, and does nothing until there is a
join code. What it says, and how, is in docs/control-center.md. Who is who is up to
identity.py, and moving into WireGuard to wireguard.py.
"""

import asyncio
import dataclasses
import itertools
import json
import logging
import random
import sqlite3
import ssl
import time
from collections import deque

from . import __version__, center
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
from .machine import ACTIONS, Machine
from .orders import Orders
from .records import Event
from .server import Socks5Server
from .system import System
from .wireguard import Way, WireGuard, is_private

log = logging.getLogger(__name__)

REPORT_SECONDS = 60
# After failures it waits twice as long each time, up to this.
MOST_SECONDS = 15 * 60
# How soon it notices another address in the settings.
NOTICE_SECONDS = 2
# For what happened since the last report, while the proxy stops.
LAST_TIMEOUT = 5
# When it tries to move into WireGuard again, if that did not work.
TRY_AGAIN_SECONDS = 60 * 60
# Events wait here until the control center has them. At most about 10 MB.
EVENTS_WAITING = 10_000
EVENTS_PER_REPORT = 2000
# How much of the logs it shows the control center: a preview, not all of them.
LOGS_PER_REPORT = 20
# The control center holds back its answer until there is an order, for about 25 seconds.
# This is the least time between two questions, in case it does not.
ASK_SECONDS = 5
MOST_ORDERS = 20
# How soon it notices that a command on the machine has ended.
RESULT_SECONDS = 0.5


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
        wireguard: WireGuard | None = None,
        machine: Machine | None = None,
        system: System | None = None,
    ) -> None:
        self._proxy = proxy
        self._orders = orders or Orders(proxy)
        # What came of the orders since the last report.
        self._done: list[dict] = []
        proxy.on_event = self._keep
        self._database = database
        self._logs = logs or LogBook()
        # An entry stays private, also after a restart or once everything is sent again.
        self._logs.all_private = lambda: self._totals_only
        self._keys = KeyFolder(keys)
        self._join_code = join_code
        self._new_key: NewKey | None = None
        self._identity: Identity | None = None
        self._wireguard = wireguard
        self._try_wireguard_at = 0.0
        # The control center's address, if it leads through the machine's own WireGuard.
        self._address_in_wireguard = ""
        self._machine = machine
        self._system = system or System()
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
            except (IdentityError, center.Refused, OSError, ValueError, sqlite3.Error) as error:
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
        self._try_wireguard_at = float("inf")  # there is no time for that now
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

        Orders are carried out meanwhile. After them, or once a command has ended, the next
        report is due at once.
        """
        seconds = min(REPORT_SECONDS * 2 ** min(failures, 10), MOST_SECONDS)
        # So that many boxes do not all come back at once after an outage.
        until = time.monotonic() + seconds * random.uniform(0.8, 1)
        asks = failures == 0
        while (left := until - time.monotonic()) > 0 and self._address == address:
            if failures == 0 and self._has_results():
                return
            if not (asks and self._identity and self._takes_orders):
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

    @property
    def _takes_orders(self) -> bool:
        return self._orders.allowed or self._takes_commands

    @property
    def _takes_commands(self) -> bool:
        """Only while root on the machine has switched that on, and only through WireGuard."""
        try:
            return bool(
                self._machine
                and self._identity
                and self._in_wireguard(self._identity)
                and self._machine.takes_commands_for(self._identity)
            )
        except (OSError, ValueError):  # a file is damaged, which reports complain about too
            return False

    def _in_wireguard(self, identity: Identity) -> bool:
        host = self._address[0]
        return self._way(identity) is not None or host == self._address_in_wireguard != ""

    def _results(self) -> list[dict]:
        """What came of commands. Like them, it goes only through WireGuard."""
        if self._machine and self._identity and self._in_wireguard(self._identity):
            return self._machine.results(self._identity)
        return []

    def _has_results(self) -> bool:
        try:
            return bool(self._results())
        except (OSError, ValueError):  # a file is damaged, which reports complain about too
            return False

    async def _ask_for_orders(self, address: tuple[str, int], identity: Identity) -> bytes | None:
        """The answer, or None if a command has ended meanwhile.

        The control center takes one request at a time, so this one has to end before the
        report. It keeps its orders if the box hangs up before it has answered.
        """
        tls = await asyncio.to_thread(identity.tls)
        asking = asyncio.create_task(self._ask(address, identity, tls, "/v1/orders", {}))
        try:
            while not (await asyncio.wait([asking], timeout=RESULT_SECONDS))[0]:
                if self._has_results():
                    return None
            return await asking
        finally:
            if not asking.done():
                asking.cancel()
                await asyncio.wait([asking])

    async def _follow_orders(self, address: tuple[str, int], identity: Identity) -> bool:
        """Ask for orders and carry them out. Return whether there is something to report."""
        given = await self._ask_for_orders(address, identity)
        if given is None:
            return True
        answer = json.loads(given)
        orders = answer.get("orders") if isinstance(answer, dict) else None
        if not isinstance(orders, list):
            raise center.Refused("it did not send a list of orders")
        for order in orders[:MOST_ORDERS]:
            match order:
                case {"id": int(number)} if 0 <= number < 2**53:
                    pass
                case _:
                    raise center.Refused("it sent an order without a number")
            error = await self._carry_out(number, order.get("signed"), identity)
            if error is not None:
                self._done.append({"id": number, "error": error})
        return bool(orders)

    async def _carry_out(self, number: int, signed: object, identity: Identity) -> str | None:
        """Return what went wrong, or "". None if the machine will say that later."""
        try:
            order = await asyncio.to_thread(identity.open_order, signed)
        except IdentityError as error:
            log.warning("control center: refused an order: %s", error)
            return str(error)
        if order.get("action") not in ACTIONS:
            return await self._orders.carry_out(order)
        if not self._machine or not self._takes_commands:
            log.warning("control center: refused a command for the machine")
            return "This box does not take commands for its machine."
        # Without its text, as the control center gets these logs too.
        log.info("control center: passed on an order to the machine")
        await asyncio.to_thread(self._machine.pass_on, number, str(signed))
        return None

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
        await self._move_into_wireguard(address, self._identity, tls)
        try:
            await self._send(address, self._identity)
        except Exception:
            # Then it was not WireGuard that did not work, so do not wait before the next try.
            self._try_wireguard_at = 0.0
            raise
        if way := self._way(self._identity):
            self._say(logging.INFO, f"reporting to {way.center_address} through WireGuard")
        else:
            self._say(logging.INFO, f"reporting to {address[0]} port {address[1]}")
        if time.time() >= self._identity.renew_from:
            # With a new key, so that a stolen one stops working too.
            key = await asyncio.to_thread(NewKey.make)
            signed = await asyncio.to_thread(self._identity.sign, key.request)
            renewing = {"signed": signed}
            answer = await self._ask(address, self._identity, tls, "/v1/renew", renewing)
            self._identity = await asyncio.to_thread(
                self._keys.renew, self._identity, key, center.certificate_in(answer)
            )
            log.info("control center: certificate renewed")

    async def _send(self, address: tuple[str, int], identity: Identity) -> None:
        """Send reports until all that waits has been sent."""
        tls = await asyncio.to_thread(identity.tls)
        while True:
            today = day_of(time.time())
            report = await self.report()
            await self._ask(address, identity, tls, "/v1/report", report)
            # Only now, so that what a failed report had is in the next one too.
            self._done = [done for done in self._done if done not in report["done"]]
            if self._machine:
                self._machine.forget(report["done"])
            if "traffic" in report:
                self._reported_day = today
            sent = report.get("events", [])
            while sent and self._waiting and self._waiting[0][0] <= sent[-1]["id"]:
                self._waiting.popleft()
            if len(sent) < EVENTS_PER_REPORT:
                break

    def _way(self, identity: Identity) -> Way | None:
        """Through WireGuard, or None as long as this box has not moved there."""
        return self._wireguard.way_of(identity) if self._wireguard else None

    async def _ask(
        self,
        address: tuple[str, int],
        identity: Identity,
        tls: ssl.SSLContext,
        path: str,
        data: dict,
    ) -> bytes:
        """Through WireGuard once this box has moved there. If that fails, this does too:
        it never goes back to the address."""
        if self._wireguard and (way := self._way(identity)):
            return await self._wireguard.ask(way, tls, "POST", path, data)
        return await center.ask(address, tls, "POST", path, data)

    async def _move_into_wireguard(
        self, address: tuple[str, int], identity: Identity, tls: ssl.SSLContext
    ) -> None:
        """Take only that way from now on, if it works. If not, the one so far stays."""
        if not self._wireguard or self._way(identity):
            return
        if time.monotonic() < self._try_wireguard_at or not self._wireguard.public_key():
            return
        self._try_wireguard_at = time.monotonic() + TRY_AGAIN_SECONDS
        try:
            moved = await self._wireguard.move(identity, address, tls)
        except (IdentityError, center.Refused, OSError, ValueError) as error:
            problem = f"WireGuard does not work, so not using it yet: {_reason(error)}"
            self._say(logging.WARNING, problem, about="wireguard")
        else:
            # That is not signed, so it does not count for an address on the internet.
            in_there = not moved and is_private(address[0])
            self._address_in_wireguard = address[0] if in_there else ""
            if moved:
                log.info("control center: from now on only through WireGuard")
            else:
                already = f"it says that {address[0]} leads through WireGuard already"
                self._say(logging.INFO, already, about="wireguard")

    async def _join(self, address: tuple[str, int], code: JoinCode) -> Identity:
        answer = await center.ask(address, trusting_nobody_yet(), "GET", "/v1/ca")
        authority = code.check_authority(answer.decode("ascii", "replace"))
        if not self._new_key:
            # Kept for the next try: if only the answer got lost, the control center can
            # tell by the key that it is the same box again.
            self._new_key = await asyncio.to_thread(NewKey.make)
        request = self._new_key.request
        joining = {"box": code.box, "request": request, "proof": code.prove(request)}
        answer = await center.ask(address, trusting(authority), "POST", "/v1/join", joining)
        identity = await asyncio.to_thread(
            self._keys.save, code, authority, self._new_key, center.certificate_in(answer)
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
            "system": self._system.to_json(),
            "opened": proxy.opened,
            "sent": proxy.sent,
            "received": proxy.received,
            "open": len(proxy.connections),
            "user_count": len(proxy.user_names),
            "needs_login": proxy.needs_login,
            "local": proxy.local,
            "orders": proxy.settings.control_center_orders,
            "machine": "allow" if self._takes_commands else "refuse",
            "done": (self._results() + self._done)[:MOST_ORDERS],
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


def _reason(error: Exception) -> str:
    match error:
        case TimeoutError():
            return "no answer in time"
        case ssl.SSLCertVerificationError():
            return f"its certificate is not right: {error.verify_message}"
        case _:
            return str(error) or type(error).__name__
