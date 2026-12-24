"""What the web UI's settings page offers to download."""

import csv
import io
import time
from collections.abc import Iterable

from .database import Database
from .server import Event


def activity(events: Iterable[Event]) -> bytes:
    """What has ended recently, latest first."""
    return _csv(
        ("time (UTC)", "kind", "user", "client", "target", "detail")
        + ("sent (bytes)", "received (bytes)", "seconds"),
        (
            (
                time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(event.time)),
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


def traffic(database: Database) -> bytes:
    """Traffic by day and user, latest first."""
    return _csv(
        ("day (UTC)", "user", "connections", "sent (bytes)", "received (bytes)"),
        database.traffic(),
    )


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
        f"'{cell}" if isinstance(cell, str) and cell.startswith(tuple("=+-@\t\r")) else cell
        for cell in row
    ]
