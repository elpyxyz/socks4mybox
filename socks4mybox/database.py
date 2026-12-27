"""What the proxy remembers across restarts, in one SQLite file."""

import asyncio
import contextlib
import dataclasses
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence

from .logs import KEPT_PER_EVENT, LogEntry
from .passwords import Secret, hash_password
from .records import Event, Usage

log = logging.getLogger(__name__)
DATABASE_ERROR = {"event": "Database error"}  # on the logs page; see logs.py
VERSION = 4
DAYS_KEPT = 365
DAYS_SHOWN = 30

_SCHEMA = (
    "CREATE TABLE users (name TEXT PRIMARY KEY, password TEXT NOT NULL) STRICT",
    # Only the latest ones, as the proxy keeps them in memory.
    """CREATE TABLE events (
        kind TEXT NOT NULL, client TEXT NOT NULL, user TEXT, target TEXT NOT NULL,
        detail TEXT NOT NULL, sent INTEGER NOT NULL, received INTEGER NOT NULL,
        seconds REAL NOT NULL, time REAL NOT NULL
    ) STRICT""",
    """CREATE TABLE traffic (
        day TEXT NOT NULL, user TEXT NOT NULL, opened INTEGER NOT NULL,
        sent INTEGER NOT NULL, received INTEGER NOT NULL,
        PRIMARY KEY (day, user)
    ) STRICT""",
)
# Added in version 2. What the web UI changed, and what it was changed from, which
# tells whether somebody has changed it outside the web UI since.
_SETTINGS_SCHEMA = (
    "CREATE TABLE settings "
    "(name TEXT PRIMARY KEY, value TEXT NOT NULL, instead_of TEXT NOT NULL) STRICT"
)
# Added in version 3: the entries of logs.py. Version 4 added their user.
_LOGS_SCHEMA = """CREATE TABLE logs (
    id INTEGER PRIMARY KEY, severity TEXT NOT NULL, event TEXT NOT NULL,
    time REAL NOT NULL, message TEXT NOT NULL, private INTEGER NOT NULL
) STRICT"""
_EVENT_FIELDS = ", ".join(field.name for field in dataclasses.fields(Event))
_LOG_FIELDS = ", ".join(field.name for field in dataclasses.fields(LogEntry))


class DatabaseError(Exception):
    """The file cannot be used."""


class NotSavedError(Exception):
    """A change was not made, worded for who asked for it."""


async def store(change: Callable[..., None], *values: object) -> None:
    """Save a change; raise NotSavedError if that fails.

    Do this before anything else, so that a full disk leaves everything as it was. It
    runs in a thread, so that hashing or a slow disk does not hold up the traffic.
    """
    try:
        await asyncio.to_thread(change, *values)
    except sqlite3.Error as error:
        log.error("cannot save to the database: %s", error, extra=DATABASE_ERROR)
        raise NotSavedError(
            f"Nothing changed: the database could not be written ({error})."
        ) from error


def day_of(when: float) -> str:
    """The day, in UTC, under which traffic at this time is kept."""
    return time.strftime("%Y-%m-%d", time.gmtime(when))


class Database:
    """Users with hashed passwords, settings, recent events, logs, and traffic by day and
    user.

    Safe to use from several threads.
    """

    def __init__(
        self, path: str, first_users: Callable[[], Mapping[str, str]] = dict
    ) -> None:
        """Open the file, or create it with ``first_users()`` (names and passwords)."""
        self._lock = threading.Lock()
        try:
            # Created here so that nobody else can read it, not even briefly.
            # SQLite gives its temporary files next to it the same permissions.
            os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
            self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        except (OSError, sqlite3.Error) as error:
            raise DatabaseError(str(error)) from error
        try:
            self._db.execute("PRAGMA temp_store = MEMORY")
            # What is deleted would otherwise still be in the file, and its copies.
            self._db.execute("PRAGMA secure_delete = ON")
            self._set_up(first_users)
            self._forget_deleted()
        except sqlite3.Error as error:
            self._db.close()
            raise DatabaseError(str(error)) from error
        except BaseException:
            self._db.close()
            raise

    def _set_up(self, first_users: Callable[[], Mapping[str, str]]) -> None:
        with self._transaction() as db:
            ((version,),) = db.execute("PRAGMA user_version")
            if version == VERSION:
                return
            if version > VERSION:
                raise DatabaseError("made by a newer version of socks4mybox")
            if version < 1:
                for statement in _SCHEMA:
                    db.execute(statement)
                db.executemany(
                    "INSERT INTO users VALUES (?, ?)",
                    ((name, hash_password(word)) for name, word in first_users().items()),
                )
            if version < 2:
                db.execute(_SETTINGS_SCHEMA)
            if version < 3:
                db.execute(_LOGS_SCHEMA)
            if version < 4:
                db.execute("ALTER TABLE logs ADD COLUMN user TEXT")
            db.execute(f"PRAGMA user_version = {VERSION}")

    def _forget_deleted(self) -> None:
        """Clear what older versions deleted but left in the file."""
        try:
            self._db.execute("VACUUM")
        except sqlite3.Error as error:
            # Such as a full disk. The next start tries again.
            log.warning(
                "cannot clear deleted data from the database: %s", error, extra=DATABASE_ERROR
            )

    @contextlib.contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Everything in the block is saved, or nothing is."""
        with self._lock, self._db:  # commits, or rolls back after an error
            self._db.execute("BEGIN IMMEDIATE")
            yield self._db

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def users(self) -> dict[str, Secret]:
        with self._lock:
            rows = self._db.execute("SELECT name, password FROM users").fetchall()
        return {name: Secret(hashed=hashed) for name, hashed in rows}

    def save_user(self, name: str, password: str) -> None:
        self.save_hashed_user(name, hash_password(password))

    def save_hashed_user(self, name: str, hashed: str) -> None:
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO users VALUES (?, ?)", (name, hashed))

    def remove_user(self, name: str) -> None:
        with self._transaction() as db:
            db.execute("DELETE FROM users WHERE name = ?", (name,))

    def settings(self) -> dict[str, tuple[str, str]]:
        """What the web UI changed: each value, and the one it replaced."""
        with self._lock:
            rows = self._db.execute("SELECT name, value, instead_of FROM settings")
            return {name: (value, instead_of) for name, value, instead_of in rows}

    def save_settings(self, changes: Mapping[str, tuple[str, str] | None]) -> None:
        """Save values as ``settings`` returns them; None forgets one."""
        with self._transaction() as db:
            for name, change in changes.items():
                if change is None:
                    db.execute("DELETE FROM settings WHERE name = ?", (name,))
                else:
                    db.execute(
                        "INSERT OR REPLACE INTO settings VALUES (?, ?, ?)", (name, *change)
                    )

    def events(self) -> list[Event]:
        """The events saved last, oldest first."""
        with self._lock:
            rows = self._db.execute(
                f"SELECT {_EVENT_FIELDS} FROM events ORDER BY rowid"
            ).fetchall()
        return [Event(*row) for row in rows]

    def logs(self) -> list[LogEntry]:
        """The log entries saved, oldest first."""
        with self._lock:
            rows = self._db.execute(
                f"SELECT {_LOG_FIELDS} FROM logs ORDER BY id"
            ).fetchall()
        entries = (LogEntry(*row) for row in rows)
        # SQLite has no bool.
        return [dataclasses.replace(e, private=bool(e.private)) for e in entries]

    def add_logs(self, entries: Sequence[LogEntry]) -> None:
        """Add these, and forget the oldest of each event."""
        with self._transaction() as db:
            db.executemany(
                f"INSERT INTO logs ({_LOG_FIELDS}) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (dataclasses.astuple(entry) for entry in entries),
            )
            db.execute(
                """DELETE FROM logs WHERE id IN (SELECT id FROM (
                    SELECT id, row_number() OVER (PARTITION BY event ORDER BY id DESC)
                    AS place FROM logs) WHERE place > ?)""",
                (KEPT_PER_EVENT,),
            )

    def record(
        self,
        day: str,
        usage: Mapping[str | None, Usage],
        events: Sequence[Event] | None,
    ) -> None:
        """Add to the traffic of a day (as in 2026-12-24) and replace the events.

        None leaves the events as they are.
        """
        with self._transaction() as db:
            db.executemany(
                """INSERT INTO traffic VALUES (?, ?, ?, ?, ?)
                ON CONFLICT DO UPDATE SET opened = opened + excluded.opened,
                    sent = sent + excluded.sent, received = received + excluded.received""",
                (
                    (day, user or "", used.opened, used.sent, used.received)
                    for user, used in usage.items()
                ),
            )
            db.execute(
                "DELETE FROM traffic WHERE day <= date(?, ?)", (day, f"-{DAYS_KEPT} days")
            )
            if events is None:
                return
            db.execute("DELETE FROM events")
            db.executemany(
                f"INSERT INTO events ({_EVENT_FIELDS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                map(dataclasses.astuple, events),
            )

    def copy(self, without_settings: Sequence[str] = ()) -> bytes:
        """A database file with everything in it now, but without these settings."""
        with contextlib.closing(sqlite3.connect(":memory:", isolation_level=None)) as copy:
            with self._lock:
                self._db.backup(copy)
            copy.executemany(
                "DELETE FROM settings WHERE name = ?", ((name,) for name in without_settings)
            )
            # What is deleted, now or earlier, is otherwise still in the file.
            copy.execute("VACUUM")
            return copy.serialize()

    def traffic(self, since: str = "") -> list[tuple[str, str, int, int, int]]:
        """Day, user, and connections opened, bytes sent and received; latest first.

        ``since`` is the first day, as in 2026-12-24.
        """
        with self._lock:
            return self._db.execute(
                "SELECT day, user, opened, sent, received FROM traffic "
                "WHERE day >= ? ORDER BY day DESC, user",
                (since,),
            ).fetchall()

    def days(self) -> list[dict]:
        """Traffic of the latest days that had any, oldest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT day, sum(opened), sum(sent), sum(received) FROM traffic "
                "GROUP BY day ORDER BY day DESC LIMIT ?",
                (DAYS_SHOWN,),
            ).fetchall()
        return [
            {"day": day, "opened": opened, "sent": sent, "received": received}
            for day, opened, sent, received in reversed(rows)
        ]

    def user_days(self, user: str) -> list[dict]:
        """All days kept on which this user had traffic, oldest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT day, opened, sent, received FROM traffic WHERE user = ? ORDER BY day",
                (user,),
            ).fetchall()
        return [
            {"day": day, "opened": opened, "sent": sent, "received": received}
            for day, opened, sent, received in rows
        ]

    def usage(self) -> dict[str, dict]:
        """Traffic of each user over all days kept, including removed users."""
        with self._lock:
            rows = self._db.execute(
                "SELECT user, sum(opened), sum(sent), sum(received) FROM traffic GROUP BY user"
            ).fetchall()
        return {
            user: {"opened": opened, "sent": sent, "received": received}
            for user, opened, sent, received in rows
        }
