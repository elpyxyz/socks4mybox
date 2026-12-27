"""Saving what the proxy did to the database, every few seconds."""

import asyncio
import contextlib
import logging
import sqlite3
import time
from collections import deque

from .database import DATABASE_ERROR, Database, day_of
from .logs import LogBook
from .records import Event
from .server import Socks5Server

log = logging.getLogger(__name__)

HISTORY_SECONDS = 120
SAVE_SECONDS = 10


class Recorder:
    """Brings back the saved logs and events, then saves new ones and the traffic.

    ``days`` and ``usage`` are what is saved, as the web UI shows it.
    """

    def __init__(self, proxy: Socks5Server, database: Database, logs: LogBook) -> None:
        self._proxy = proxy
        self._database = database
        self._logs = logs
        saved_logs = database.logs()
        logs.restore(saved_logs)
        self._saved_log = saved_logs[-1].id if saved_logs else 0
        proxy.events.extend(database.events())
        self._saved_event = proxy.events[-1] if proxy.events else None
        self.days = database.days()
        self.usage = database.usage()
        self._totals_outdated = False
        self._saving = asyncio.Lock()
        # Bytes [sent, received] in each of the last seconds, oldest first.
        self.history = deque([[0, 0]] * HISTORY_SECONDS, maxlen=HISTORY_SECONDS)
        # Both are there once it has started.
        self._sampler: asyncio.Task
        self._saver: asyncio.Task

    def start(self) -> None:
        self._sampler = asyncio.create_task(self._sample())
        self._saver = asyncio.create_task(self._save_regularly())

    async def close(self) -> None:
        """Stop. Call ``save`` once the proxy has ended its connections."""
        for task in (self._sampler, self._saver):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _save_regularly(self) -> None:
        while True:
            await asyncio.sleep(SAVE_SECONDS)
            # Not cut short by close(), so that nothing is saved twice or lost.
            saving = asyncio.create_task(self.save())
            try:
                await asyncio.shield(saving)
            except asyncio.CancelledError:
                await saving
                raise

    async def save(self) -> None:
        """Save logs, events and traffic. If that fails, the next call tries again."""
        # One at a time, or a download could save the same logs as the regular saving.
        async with self._saving:
            await self._save_logs()
            await self._save_activity()

    async def _save_logs(self) -> None:
        entries = self._logs.entries(after=self._saved_log)
        if not entries:
            return
        try:
            await asyncio.to_thread(self._database.add_logs, entries)
        except sqlite3.Error as error:
            log.error("cannot save the logs: %s", error, extra=DATABASE_ERROR)
        else:
            self._saved_log = entries[-1].id

    async def _save_activity(self) -> None:
        proxy = self._proxy
        events: list[Event] | None = list(proxy.events)
        latest = events[-1] if events else None
        usage = proxy.usage.copy()
        if latest is self._saved_event:
            if not usage:
                if self._totals_outdated:
                    await self._read_totals()
                return
            events = None  # they are in the database already
        proxy.usage.clear()
        day = day_of(time.time())
        try:
            # In a thread, so that a slow disk does not hold up the traffic.
            await asyncio.to_thread(self._database.record, day, usage, events)
        except sqlite3.Error as error:
            log.error("cannot save traffic and events: %s", error, extra=DATABASE_ERROR)
            for user, used in usage.items():
                total = proxy.usage[user]
                total.opened += used.opened
                total.sent += used.sent
                total.received += used.received
            return
        self._saved_event = latest
        await self._read_totals()

    async def _read_totals(self) -> None:
        """Have the web UI show what is saved. If that fails, it shows the old totals
        until the next save."""
        self._totals_outdated = True
        try:
            self.days = await asyncio.to_thread(self._database.days)
            self.usage = await asyncio.to_thread(self._database.usage)
        except sqlite3.Error as error:
            log.error("cannot read the saved traffic: %s", error, extra=DATABASE_ERROR)
        else:
            self._totals_outdated = False

    async def _sample(self) -> None:
        sent, received = self._proxy.sent, self._proxy.received
        while True:
            await asyncio.sleep(1)
            self.history.append(
                [self._proxy.sent - sent, self._proxy.received - received]
            )
            sent, received = self._proxy.sent, self._proxy.received
