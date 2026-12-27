"""What the server keeps count of: open connections, what ended, and usage."""

import asyncio
import time
from dataclasses import dataclass, field


@dataclass
class Connection:
    """One relayed connection, or UDP relay with the destination it last sent to.

    ``sent`` and ``received`` are the client's view. ``host`` is what the client asked
    for, and ``ip`` the address that led to, or "" while that is being looked up.
    """

    id: int
    client: str
    user: str | None
    host: str
    port: int
    task: asyncio.Task = field(repr=False)
    started: float = field(default_factory=time.time)
    sent: int = 0
    received: int = 0
    udp: bool = False
    ip: str = ""

    @property
    def target(self) -> str:
        address = format_address((self.host, self.port)) if self.host else ""
        return f"UDP {address}".rstrip() if self.udp else address

    def to_json(self) -> dict:
        return {name: value for name, value in vars(self).items() if name != "task"}


@dataclass
class Event:
    """Something that ended: a connection, a request or a login attempt."""

    kind: str  # "closed", "failed" or "login"
    client: str
    user: str | None = None
    target: str = ""
    detail: str = ""
    sent: int = 0
    received: int = 0
    seconds: float = 0
    time: float = field(default_factory=time.time)


@dataclass
class Usage:
    """How much a user has used the proxy."""

    opened: int = 0
    sent: int = 0
    received: int = 0


def format_address(address: tuple | None) -> str:
    if not address:
        return "unknown client"
    host, port = address[:2]
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
