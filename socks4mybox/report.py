"""What a report to the control center says, and what waits here until it has it.

How a report gets there is up to agent.py.
"""

import asyncio
import dataclasses
import itertools
import time
from collections import deque

from . import __version__
from .database import DAYS_SHOWN, Database, day_of
from .logs import LogBook
from .orders import MOST_ORDERS
from .records import Event
from .server import Socks5Server
from .system import System

# Events wait here until the control center has them. At most about 10 MB.
EVENTS_WAITING = 10_000
EVENTS_PER_REPORT = 2000
# How much of the logs it shows the control center: a preview, not all of them.
LOGS_PER_REPORT = 20


class Reports:
    def __init__(
        self, proxy: Socks5Server, database: Database | None, logs: LogBook, system: System
    ) -> None:
        self._proxy = proxy
        self._database = database
        self._logs = logs
        self._system = system
        proxy.on_event = self._keep
        # An entry stays private, also after a restart or once everything is sent again.
        logs.all_private = lambda: self._totals_only
        self._waiting: deque[tuple[int, Event]] = deque()
        self._event_ids = itertools.count(1)
        self._dropped = 0
        # What came of the orders since the last report.
        self._done: list[dict] = []
        # The day of the last report, from which on traffic may have changed since.
        self._reported_day = ""

    @property
    def _totals_only(self) -> bool:
        return self._proxy.settings.control_center_report == "totals"

    def _keep(self, event: Event) -> None:
        number = next(self._event_ids)
        if not self._proxy.settings.control_center_host or self._totals_only:
            self._waiting.clear()
            return
        if event.kind == "login" and event.user not in self._proxy.user_names:
            # It can be anything, such as a password typed in the wrong place.
            event = dataclasses.replace(event, user=None)
        if len(self._waiting) >= EVENTS_WAITING:
            self._waiting.popleft()
            self._dropped += 1
        self._waiting.append((number, event))

    def add_done(self, order: int, error: str) -> None:
        """What came of an order: what went wrong, or ""."""
        self._done.append({"id": order, "error": error})

    async def make(self, takes_commands: bool, results: list[dict]) -> dict:
        """Everything the control center learns: what the web UI shows, but no secrets.

        If the settings say so, only the totals: nothing about any one user. Passwords,
        their hashes, keys and codes must never be in here. ``results`` are what came of
        commands on the machine.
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
            "machine": "allow" if takes_commands else "refuse",
            "done": (results + self._done)[:MOST_ORDERS],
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

    def forget(self, report: dict, day: str) -> bool:
        """What was in a report that the control center has now, and was begun on ``day``.
        Return whether more events may wait."""
        self._done = [done for done in self._done if done not in report["done"]]
        if "traffic" in report:
            self._reported_day = day
        sent = report.get("events", [])
        while sent and self._waiting and self._waiting[0][0] <= sent[-1]["id"]:
            self._waiting.popleft()
        return len(sent) == EVENTS_PER_REPORT
