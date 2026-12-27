"""What the web UI's logs page shows: the program's own log, kept across restarts.

Everything in it also goes to the usual log. There a record is a line of text. Here it
also has an event, a short name for what kind of thing happened, and the user of the proxy
it is about, if any. Code that logs can name both, with
``extra={"event": "Login refused", "user": "alice"}``.
"""

import dataclasses
import logging
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass

# Of each event, so that one that happens all the time does not push out the others.
KEPT_PER_EVENT = 100
MAX_MESSAGE = 2000
# What the control center gets of a record that is private.
PRIVATE = "The box keeps the details to itself."

# For records that do not name their event, by the module they come from.
_EVENTS = {
    "socks4mybox.agent": "Control center",
    "socks4mybox.identity": "Control center",
    "socks4mybox.orders": "Control center",
    "socks4mybox.control": "Web UI",
    "socks4mybox.public_address": "Public address",
}


@dataclass(frozen=True)
class LogEntry:
    id: int  # higher is later
    severity: str  # "info", "warning" or "error"
    event: str
    user: str | None  # of the proxy; also a name that a refused login gave
    time: float
    message: str
    # Whether it may hold what only this box should know; see ``preview``.
    private: bool = False


class LogBook(logging.Handler):
    """Keeps the latest entries. Give it to a logger with ``addHandler``.

    Records can come from any thread; ``logging`` holds the handler's lock around
    ``emit``.
    """

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self._last_id = 0
        self._by_event: defaultdict[str, deque[LogEntry]] = defaultdict(
            lambda: deque(maxlen=KEPT_PER_EVENT)
        )
        # Whether everything is private at the moment. The agent replaces it.
        self.all_private: Callable[[], bool] = lambda: False

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.exc_info and record.exc_info[1]:
                # Without the traceback, which is in the usual log.
                error = record.exc_info[1]
                message += f": {type(error).__name__}: {error}"
        except Exception:
            self.handleError(record)
            return
        user = getattr(record, "user", None)
        self._last_id += 1
        self._add(
            LogEntry(
                self._last_id,
                _severity(record.levelno),
                getattr(record, "event", None) or _EVENTS.get(record.name, "Proxy"),
                None if user is None else _clean(user),
                record.created,
                _clean(message),
                getattr(record, "private", False) or self.all_private(),
            )
        )

    def _add(self, entry: LogEntry) -> None:
        self._by_event[entry.event].append(entry)

    def restore(self, saved: Iterable[LogEntry]) -> None:
        """Put what an earlier run saved before what is here already."""
        saved = list(saved)
        assert self.lock  # a handler could be made to go without
        with self.lock:
            here = self._sorted()
            self._by_event.clear()
            for entry in saved:
                self._add(entry)
            self._last_id = max((entry.id for entry in saved), default=0)
            for entry in here:
                self._last_id += 1
                self._add(dataclasses.replace(entry, id=self._last_id))

    def entries(self, after: int = 0) -> list[LogEntry]:
        """Those with a higher ``id`` than ``after``, oldest first."""
        assert self.lock  # a handler could be made to go without
        with self.lock:
            return self._sorted(after)

    def _sorted(self, after: int = 0) -> list[LogEntry]:
        found = (e for kept in self._by_event.values() for e in kept if e.id > after)
        return sorted(found, key=lambda entry: entry.id)

    def preview(self, count: int) -> list[LogEntry]:
        """The latest ones for others to see, oldest first."""
        return [
            dataclasses.replace(entry, user=None, message=PRIVATE) if entry.private else entry
            for entry in self.entries()[-count:]
        ]


def _clean(text: str) -> str:
    if len(text) > MAX_MESSAGE:
        text = text[:MAX_MESSAGE] + "…"
    # SQLite takes no half characters, which file names can have.
    return text.encode(errors="replace").decode()


def _severity(level: int) -> str:
    if level >= logging.ERROR:
        return "error"
    return "warning" if level >= logging.WARNING else "info"
