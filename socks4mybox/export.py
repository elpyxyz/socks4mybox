"""What the web UI offers to download."""

import csv
import io
import re
import time
from collections.abc import Iterable

from .database import Database
from .logs import LogEntry
from .records import Event


def activity(events: Iterable[Event]) -> bytes:
    """What has ended recently, latest first."""
    return _csv(
        ("time (UTC)", "kind", "user", "client", "target", "detail")
        + ("sent (bytes)", "received (bytes)", "seconds"),
        (
            (
                _utc(event.time),
                event.kind,
                event.user or "",
                event.client,
                event.target,
                event.detail,
                event.sent,
                event.received,
                round(event.seconds, 1),
            )
            for event in events
        ),
    )


def logs(entries: Iterable[LogEntry]) -> bytes:
    """The entries in the order given."""
    return _csv(
        ("time (UTC)", "severity", "event", "user", "what happened"),
        ((_utc(e.time), e.severity, e.event, e.user or "", e.message) for e in entries),
    )


def _utc(when: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(when))


def traffic(database: Database) -> bytes:
    """Traffic by day and user, latest first."""
    return _csv(
        ("day (UTC)", "user", "connections", "sent (bytes)", "received (bytes)"),
        database.traffic(),
    )


# Where a spreadsheet may see a cell begin: after a semicolon too, as that separates
# cells in much of Europe.
_FORMULA = re.compile(r"""(^|[;\r\n])(["\t ]*)(?=[=+@-])""")


def _csv(header: Iterable[str], rows: Iterable[Iterable[str | int | float]]) -> bytes:
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(header)
    writer.writerows(map(_harmless, rows))
    # The mark at the start tells Excel that this is UTF-8.
    return text.getvalue().encode("utf-8-sig", errors="replace")


def _harmless(row: Iterable[str | int | float]) -> list[str | int | float]:
    """Keep a spreadsheet from running a name that a stranger sent as a formula."""
    return [
        _FORMULA.sub(r"\1'\2", cell) if isinstance(cell, str) else cell for cell in row
    ]
