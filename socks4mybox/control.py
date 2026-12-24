"""The web UI's API: a small JSON-over-HTTP server on a Unix socket.

It listens on a Unix socket, not a port, because clients of the proxy can reach
any port the proxy's machine can. A web server in front (see webui/) serves the
page and passes /api/ on to this socket.
"""

import asyncio
import contextlib
import dataclasses
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
from collections import deque
from collections.abc import Callable
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie

from .database import Database
from .limits import LoginThrottle, Throttle, is_guessable
from .server import Socks5Server
from .users import check_user

log = logging.getLogger(__name__)

COOKIE = "socks4mybox"
# Marks a browser that has logged in before; see _log_in.
KNOWN_COOKIE = "socks4mybox-known"
KNOWN_SECONDS = 365 * 24 * 60 * 60
KNOWN_KEPT = 100
SESSION_SECONDS = 12 * 60 * 60
MAX_BODY = 16 * 1024
READ_TIMEOUT = 10
WRONG_LOGINS_IN_TOTAL = 100
HISTORY_SECONDS = 120
SAVE_SECONDS = 10


class HTTPError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


class ControlServer:
    """The API, which also saves what the proxy did to the database."""

    def __init__(self, proxy: Socks5Server, database: Database, password: str) -> None:
        self._proxy = proxy
        self._database = database
        self._users = set(database.users())
        proxy.events.extend(database.events())
        self._saved_event = proxy.events[-1] if proxy.events else None
        self._days = database.days()
        self._usage = database.usage()
        self._password = password.encode()
        self._sessions: dict[str, float] = {}
        self._known: deque[str] = deque(maxlen=KNOWN_KEPT)
        self._wrong_logins = LoginThrottle()
        self._wrong_in_total = Throttle(WRONG_LOGINS_IN_TOTAL)
        self._started = time.time()
        # Bytes [sent, received] in each of the last seconds, oldest first.
        self._history = deque([[0, 0]] * HISTORY_SECONDS, maxlen=HISTORY_SECONDS)
        self._server: asyncio.Server | None = None
        self._sampler: asyncio.Task | None = None
        self._saver: asyncio.Task | None = None

    async def start(self, path: str, mode: int = 0o600) -> None:
        """Listen on ``path``. ``mode`` decides which other accounts can connect."""
        self._server = await asyncio.start_unix_server(self._serve, path)
        os.chmod(path, mode)
        self._sampler = asyncio.create_task(self._sample())
        self._saver = asyncio.create_task(self._save_regularly())

    async def close(self) -> None:
        """Stop answering. Call ``save`` once the proxy has ended its connections."""
        self._server.close()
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
        """Save events and traffic. If that fails, the next call tries again."""
        proxy = self._proxy
        events = list(proxy.events)
        latest = events[-1] if events else None
        usage = proxy.usage.copy()
        if latest is self._saved_event and not usage:
            return
        proxy.usage.clear()
        day = time.strftime("%Y-%m-%d", time.gmtime())
        try:
            # In a thread, so that a slow disk does not hold up the traffic.
            await asyncio.to_thread(self._database.record, day, usage, events)
        except sqlite3.Error as error:
            log.error("cannot save traffic and events: %s", error)
            for user, used in usage.items():
                total = proxy.usage[user]
                total.opened += used.opened
                total.sent += used.sent
                total.received += used.received
            return
        self._saved_event = latest
        self._days = await asyncio.to_thread(self._database.days)
        self._usage = await asyncio.to_thread(self._database.usage)

    async def _sample(self) -> None:
        sent, received = self._proxy.sent, self._proxy.received
        while True:
            await asyncio.sleep(1)
            self._history.append(
                [self._proxy.sent - sent, self._proxy.received - received]
            )
            sent, received = self._proxy.sent, self._proxy.received

    # HTTP: one request per connection, which is how nginx talks to us.

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        extra = []
        try:
            async with asyncio.timeout(READ_TIMEOUT):
                method, path, headers, body = await _read_request(reader)
            status, answer, extra = self._route(method, path, headers, body)
        except HTTPError as error:
            status, answer = error.status, {"error": str(error)}
        except (TimeoutError, asyncio.IncompleteReadError, OSError):
            writer.close()
            return
        except Exception:
            log.exception("web UI request failed")
            status = HTTPStatus.INTERNAL_SERVER_ERROR
            answer = {"error": "The proxy hit an unexpected error. See its log."}

        content = json.dumps(answer).encode()
        lines = [
            f"HTTP/1.1 {status.value} {status.phrase}",
            "Content-Type: application/json",
            f"Content-Length: {len(content)}",
            "Cache-Control: no-store",
            "Connection: close",
            *(f"{name}: {value}" for name, value in extra),
        ]
        with contextlib.suppress(OSError):
            writer.write("\r\n".join(lines).encode() + b"\r\n\r\n" + content)
            await writer.drain()
        writer.close()

    def _route(
        self, method: str, path: str, headers: dict[str, str], body: bytes
    ) -> tuple[HTTPStatus, dict, list[tuple[str, str]]]:
        if (method, path) == ("GET", "/api/health"):
            return HTTPStatus.OK, {"ok": True}, []

        data = {}
        if method == "POST":
            # Another site cannot send this type without the browser asking us
            # first, so it cannot act through a logged-in browser.
            if headers.get("content-type") != "application/json":
                raise HTTPError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send JSON.")
            try:
                data = json.loads(body)
            except (ValueError, RecursionError):
                data = None
            if not isinstance(data, dict):
                raise HTTPError(HTTPStatus.BAD_REQUEST, "Send a JSON object.")

        if (method, path) == ("POST", "/api/login"):
            session, known = self._log_in(data, headers)
            cookies = [
                _cookie(COOKIE, session, SESSION_SECONDS, headers),
                _cookie(KNOWN_COOKIE, known, KNOWN_SECONDS, headers),
            ]
            return HTTPStatus.OK, {}, [("Set-Cookie", cookie) for cookie in cookies]

        token = _read_cookie(headers, COOKIE)
        if self._sessions.get(token, 0) < time.time():
            raise HTTPError(HTTPStatus.UNAUTHORIZED, "Log in first.")

        match method, path:
            case "GET", "/api/state":
                return HTTPStatus.OK, self._state(), []
            case "POST", "/api/logout":
                del self._sessions[token]
                return HTTPStatus.OK, {}, [("Set-Cookie", _cookie(COOKIE, "", 0, headers))]
            case "POST", "/api/users/save":
                self._save_user(data)
            case "POST", "/api/users/remove":
                self._remove_user(_text(data, "name"))
            case "POST", "/api/connections/close":
                connection_id = data.get("id")
                if not isinstance(connection_id, int):
                    raise HTTPError(HTTPStatus.BAD_REQUEST, "“id” must be a number.")
                self._proxy.disconnect(connection_id)
            case _:
                raise HTTPError(HTTPStatus.NOT_FOUND, "No such endpoint.")
        return HTTPStatus.OK, {}, []

    def _log_in(self, data: dict, headers: dict[str, str]) -> tuple[str, str]:
        """Check the password; return tokens for the session and for the browser.

        Wrong passwords are counted by visitor, but Docker can make all visitors
        look like one. So a browser that has logged in before is counted by
        itself, and others cannot use up its attempts. Neither can they lock out
        anyone if the password is a strong one; see LoginThrottle.

        Who connects to the socket directly can claim to be any visitor, so there is
        a limit for all of them together as well.
        """
        known = _read_cookie(headers, KNOWN_COOKIE)
        if known not in self._known:
            known = ""
        visitor = known or headers.get("x-real-ip", "")
        given = _text(data, "password").encode(errors="replace")
        if self._wrong_logins.refuses(visitor, None, given) or (
            not known and is_guessable(given) and self._wrong_in_total.blocked(None)
        ):
            raise HTTPError(
                HTTPStatus.TOO_MANY_REQUESTS,
                "Too many attempts. Wait a minute, then try again.",
            )
        if not hmac.compare_digest(given, self._password):
            log.warning("web UI: wrong password")
            self._wrong_logins.failed(visitor, None)
            if not known and not self._wrong_in_total.blocked(None):
                self._wrong_in_total.failed(None)
            raise HTTPError(HTTPStatus.FORBIDDEN, "That password is not right.")
        now = time.time()
        self._sessions = {t: end for t, end in self._sessions.items() if end > now}
        token = secrets.token_urlsafe(32)
        self._sessions[token] = now + SESSION_SECONDS
        if not known:
            known = secrets.token_urlsafe(32)
            self._known.append(known)
        return token, known

    def _state(self) -> dict:
        proxy = self._proxy
        return {
            "now": time.time(),
            "started": self._started,
            "port": proxy.addresses[0][1],
            "opened": proxy.opened,
            "sent": proxy.sent,
            "received": proxy.received,
            "history": list(self._history),
            "users": sorted(self._users, key=str.casefold),
            "connections": [
                {
                    field.name: getattr(connection, field.name)
                    for field in dataclasses.fields(connection)
                    if field.name != "task"
                }
                for connection in proxy.connections.values()
            ],
            "events": [dataclasses.asdict(event) for event in reversed(proxy.events)],
            "days": self._days,
            "usage": self._usage,
        }

    def _save_user(self, data: dict) -> None:
        name, password = _text(data, "name"), _text(data, "password")
        try:
            check_user(name, password)
        except ValueError as error:
            raise HTTPError(HTTPStatus.BAD_REQUEST, str(error)) from None
        exists = name in self._users
        if exists and data.get("replace") is not True:
            raise HTTPError(HTTPStatus.CONFLICT, f"There is already a user “{name}”.")
        if data.get("replace") is True and not exists:
            raise HTTPError(HTTPStatus.NOT_FOUND, f"There is no user “{name}”.")
        self._store(self._database.save_user, name, password)
        self._users.add(name)
        self._proxy.set_user(name, password)

    def _remove_user(self, name: str) -> None:
        if name not in self._users:
            raise HTTPError(HTTPStatus.NOT_FOUND, f"There is no user “{name}”.")
        self._store(self._database.remove_user, name)
        self._users.remove(name)
        self._proxy.remove_user(name)

    def _store(self, change: Callable[..., None], *values: str) -> None:
        """Save first, so that a full disk leaves everything as it was."""
        try:
            change(*values)
        except sqlite3.Error as error:
            log.error("cannot save users: %s", error)
            raise HTTPError(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Nothing changed: the database could not be written ({error}).",
            ) from error


async def _read_request(
    reader: asyncio.StreamReader,
) -> tuple[str, str, dict[str, str], bytes]:
    try:
        head = await reader.readuntil(b"\r\n\r\n")
        request, *lines = head.decode("latin-1").split("\r\n")
        method, path, _version = request.split(" ")
        headers = {}
        for line in filter(None, lines):
            name, _, value = line.partition(":")
            headers[name.lower()] = value.strip()
        length = int(headers.get("content-length", 0))
        if length < 0:
            raise ValueError
    except (ValueError, asyncio.LimitOverrunError):
        raise HTTPError(HTTPStatus.BAD_REQUEST, "Malformed request.") from None
    if length > MAX_BODY:
        raise HTTPError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request too large.")
    return method, path, headers, await reader.readexactly(length)


def _text(data: dict, name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str):
        raise HTTPError(HTTPStatus.BAD_REQUEST, f"“{name}” must be text.")
    return value


def _read_cookie(headers: dict[str, str], name: str) -> str:
    try:
        cookie = SimpleCookie(headers.get("cookie", "")).get(name)
    except CookieError:
        return ""
    return cookie.value if cookie else ""


def _cookie(name: str, token: str, seconds: int, headers: dict[str, str]) -> str:
    cookie = f"{name}={token}; Path=/api; Max-Age={seconds}; HttpOnly; SameSite=Strict"
    # Set by Caddy when the browser came over HTTPS.
    if headers.get("x-forwarded-proto") == "https":
        cookie += "; Secure"
    return cookie
