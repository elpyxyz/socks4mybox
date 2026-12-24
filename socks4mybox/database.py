"""What the proxy remembers across restarts, in one SQLite file."""

import contextlib
import dataclasses
import os
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence

from .passwords import Secret, hash_password
from .server import Event, Usage

VERSION = 1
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
_EVENT_FIELDS = ", ".join(field.name for field in dataclasses.fields(Event))


class DatabaseError(Exception):
    pass


class Database:
    """Users with hashed passwords, recent events, and traffic by day and user.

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
            self._set_up(first_users)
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
            if version:
                raise DatabaseError("made by a newer version of socks4mybox")
            for statement in _SCHEMA:
                db.execute(statement)
            db.executemany(
                "INSERT INTO users VALUES (?, ?)",
                ((name, hash_password(word)) for name, word in first_users().items()),
            )
            db.execute(f"PRAGMA user_version = {VERSION}")

    @contextlib.contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Everything in the block is saved, or nothing is."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
                self._db.execute("COMMIT")
            except BaseException:
                # Some errors, such as a full disk, have already ended it.
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def users(self) -> dict[str, Secret]:
        with self._lock:
            rows = self._db.execute("SELECT name, password FROM users").fetchall()
        return {name: Secret(hashed=hashed) for name, hashed in rows}

    def save_user(self, name: str, password: str) -> None:
        hashed = hash_password(password)
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO users VALUES (?, ?)", (name, hashed))

    def remove_user(self, name: str) -> None:
        with self._transaction() as db:
            db.execute("DELETE FROM users WHERE name = ?", (name,))

    def events(self) -> list[Event]:
        """The events saved last, oldest first."""
        with self._lock:
            rows = self._db.execute(
                f"SELECT {_EVENT_FIELDS} FROM events ORDER BY rowid"
            ).fetchall()
        return [Event(*row) for row in rows]

    def record(
        self, day: str, usage: Mapping[str | None, Usage], events: Sequence[Event]
    ) -> None:
        """Add to the traffic of a day (as in 2026-12-24) and replace the events."""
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
            db.execute("DELETE FROM events")
            db.executemany(
                f"INSERT INTO events ({_EVENT_FIELDS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                map(dataclasses.astuple, events),
            )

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
