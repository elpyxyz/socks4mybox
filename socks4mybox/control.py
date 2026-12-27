"""The web UI's API: a small JSON-over-HTTP server on a Unix socket.

It listens on a Unix socket, not a port, because clients of the proxy can reach
any port the proxy's machine can. A web server in front (see webui/) serves the
page and passes /api/ on to this socket.
"""

import asyncio
import contextlib
import dataclasses
import json
import logging
import os
import sqlite3
import time
from collections.abc import Mapping
from http import HTTPStatus

from . import export, restart
from .accounts import USERS_CHANGED, Accounts, NoSuchUserError, UserExistsError
from .database import DATABASE_ERROR, Database, NotSavedError
from .logs import LogBook
from .passwords import Secret, check_new_password
from .public_address import PublicAddress
from .recorder import Recorder
from .restart import DEFAULT_MEMORY, RestartRequests
from .saved_settings import PASSWORD_SETTING, SavedSettings
from .server import Socks5Server
from .sessions import KNOWN_COOKIE, SESSION_SECONDS, Sessions
from .settings import most_connections
from .users import check_user
from .web import HTTPError, make_cookie, read_cookie, read_request, text

log = logging.getLogger(__name__)

COOKIE = "socks4mybox"
KNOWN_SECONDS = 365 * 24 * 60 * 60
READ_TIMEOUT = 10
LOOKUP_TIMEOUT = 5

# How the API answers the errors of the files it uses.
_STATUS_OF: dict[type[Exception], HTTPStatus] = {
    UserExistsError: HTTPStatus.CONFLICT,
    NoSuchUserError: HTTPStatus.NOT_FOUND,
    NotSavedError: HTTPStatus.INTERNAL_SERVER_ERROR,
}


class ControlServer:
    """The API. What it has done is in files of their own.

    ``password`` is the one the proxy was started with; see saved_settings.py.
    ``docker`` holds settings only Docker can change, by their name in .env. The web
    UI can ask for others through ``restarts``. ``logs`` holds what the logs page shows.
    """

    def __init__(
        self,
        proxy: Socks5Server,
        database: Database,
        password: str,
        docker: Mapping[str, str] = {},
        public_address: PublicAddress | None = None,
        restarts: RestartRequests | None = None,
        logs: LogBook | None = None,
    ) -> None:
        self._proxy = proxy
        self._database = database
        self._logs = logs or LogBook()
        self._recorder = Recorder(proxy, database, self._logs)
        self._docker = docker
        self._restarts = restarts
        self._sessions = Sessions(Secret(password=password))
        memory = int(docker.get("PROXY_MEMORY") or DEFAULT_MEMORY)
        self._saved = SavedSettings(
            proxy, database, self._sessions, password, most_connections(memory)
        )
        # Held from checking a change until it is made.
        self._changing = asyncio.Lock()
        self.accounts = Accounts(proxy, database, self._changing)
        self._exporting = asyncio.Lock()
        self._public_address = public_address or PublicAddress()
        self._server: asyncio.Server  # there once it has started

    async def start(self, path: str, mode: int = 0o600) -> None:
        """Listen on ``path``. ``mode`` decides which other accounts can connect."""
        self._server = await asyncio.start_unix_server(self._serve, path)
        os.chmod(path, mode)
        self._recorder.start()

    async def close(self) -> None:
        """Stop answering. Call ``save`` once the proxy has ended its connections."""
        self._server.close()
        self._public_address.stop()
        await self._recorder.close()

    async def save(self) -> None:
        """Save logs, events and traffic. If that fails, the next call tries again."""
        await self._recorder.save()

    # HTTP: one request per connection, which is how Caddy talks to us.

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        answer: dict | bytes
        extra: list[tuple[str, str]] = []
        try:
            async with asyncio.timeout(READ_TIMEOUT):
                method, path, headers, body = await read_request(reader)
            status, answer, extra = await self._route(method, path, headers, body)
        except HTTPError as error:
            status, answer = error.status, {"error": str(error)}
        except tuple(_STATUS_OF) as error:
            status, answer = _STATUS_OF[type(error)], {"error": str(error)}
        except (TimeoutError, asyncio.IncompleteReadError, OSError):
            writer.close()
            return
        except Exception:
            log.exception("web UI request failed", extra={"event": "Unexpected error"})
            status = HTTPStatus.INTERNAL_SERVER_ERROR
            answer = {"error": "The proxy hit an unexpected error. See its log."}

        if isinstance(answer, bytes):
            content, kind = answer, "application/octet-stream"
        else:
            content, kind = json.dumps(answer).encode(), "application/json"
        lines = [
            f"HTTP/1.1 {status.value} {status.phrase}",
            f"Content-Type: {kind}",
            f"Content-Length: {len(content)}",
            "Cache-Control: no-store",
            "Connection: close",
            *(f"{name}: {value}" for name, value in extra),
        ]
        with contextlib.suppress(OSError):
            writer.write("\r\n".join(lines).encode() + b"\r\n\r\n" + content)
            await writer.drain()
        writer.close()

    async def _route(
        self, method: str, path: str, headers: dict[str, str], body: bytes
    ) -> tuple[HTTPStatus, dict | bytes, list[tuple[str, str]]]:
        """Return the status, the answer as JSON or a file, and more headers."""
        if (method, path) == ("GET", "/api/health"):
            return HTTPStatus.OK, {"ok": True}, []

        data: dict = {}
        if method == "POST":
            # Another site cannot send this type without the browser asking us
            # first, so it cannot act through a logged-in browser.
            if headers.get("content-type") != "application/json":
                raise HTTPError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send JSON.")
            try:
                sent = json.loads(body)
            except (ValueError, RecursionError):
                sent = None
            if not isinstance(sent, dict):
                raise HTTPError(HTTPStatus.BAD_REQUEST, "Send a JSON object.")
            data = sent

        if (method, path) == ("POST", "/api/login"):
            session, known = await self._sessions.log_in(text(data, "password"), headers)
            cookies = [
                make_cookie(COOKIE, session, SESSION_SECONDS, headers),
                make_cookie(KNOWN_COOKIE, known, KNOWN_SECONDS, headers),
            ]
            return HTTPStatus.OK, {}, [("Set-Cookie", cookie) for cookie in cookies]

        token = read_cookie(headers, COOKIE)
        if not self._sessions.is_open(token):
            raise HTTPError(HTTPStatus.UNAUTHORIZED, "Log in first.")

        match method, path:
            case "GET", "/api/state":
                return HTTPStatus.OK, self._state(), []
            case "GET", "/api/logs":
                entries = [dataclasses.asdict(entry) for entry in self._logs.entries()]
                return HTTPStatus.OK, {"logs": entries[::-1]}, []
            case "GET", "/api/settings":
                return HTTPStatus.OK, self._settings(), []
            case (
                "GET",
                "/api/export/database"
                | "/api/export/activity"
                | "/api/export/traffic"
                | "/api/export/logs",
            ):
                return HTTPStatus.OK, await self._export(path.rpartition("/")[2]), []
            case "POST", "/api/settings/save":
                async with self._changing:
                    await self._save_settings(data)
                return HTTPStatus.OK, self._settings(), []
            case "POST", "/api/restart":
                async with self._changing:
                    await self._ask_for_restart(data)
            case "POST", "/api/restart/cancel":
                async with self._changing:
                    if self._restarts:
                        self._restarts.cancel()
            case "POST", "/api/password":
                async with self._changing:
                    await self._change_password(data, headers, token)
            case "POST", "/api/public-address":
                return HTTPStatus.OK, await self._find_public_address(data), []
            case "POST", "/api/logout":
                self._sessions.end(token)
                return HTTPStatus.OK, {}, [("Set-Cookie", make_cookie(COOKIE, "", 0, headers))]
            case "POST", "/api/users/save":
                await self._save_user(data)
            case "POST", "/api/users/remove":
                name = text(data, "name")
                await self.accounts.remove(name)
                log.info("web UI: removed user %r", name, extra=USERS_CHANGED | {"user": name})
            case "POST", "/api/users/days":
                days = await self._user_days(text(data, "name"))
                return HTTPStatus.OK, {"days": days}, []
            case "POST", "/api/connections/close":
                connection_id = data.get("id")
                if not isinstance(connection_id, int):
                    raise HTTPError(HTTPStatus.BAD_REQUEST, "“id” must be a number.")
                if ended := self._proxy.disconnect(connection_id):
                    log.info(
                        "web UI: disconnected connection %d",
                        connection_id,
                        extra={"user": ended.user},
                    )
            case _:
                raise HTTPError(HTTPStatus.NOT_FOUND, "No such endpoint.")
        return HTTPStatus.OK, {}, []

    async def _change_password(
        self, data: dict, headers: dict[str, str], token: str
    ) -> None:
        """Needs the current one, so that an unattended browser is not enough."""
        new = text(data, "new")
        try:
            check_new_password(new)
        except ValueError as error:
            raise HTTPError(HTTPStatus.BAD_REQUEST, str(error)) from None
        await self._sessions.check_password(text(data, "current"), headers)
        await self._saved.change_password(new)
        self._sessions.end_others(token)

    async def _save_settings(self, data: dict) -> None:
        try:
            await self._saved.change(data)
        except ValueError as error:
            raise HTTPError(HTTPStatus.BAD_REQUEST, str(error)) from None

    def _settings(self) -> dict:
        settings = self._proxy.settings
        return {
            "settings": settings.to_json(),
            "defaults": self._saved.defaults.to_json(),
            "most_connections": self._saved.most_connections,
            "docker": dict(self._docker),
            "local": self._proxy.local,
            "restart": self._restarts.state() if self._restarts else None,
        }

    async def _user_days(self, name: str) -> list[dict]:
        try:
            return await asyncio.to_thread(self._database.user_days, name)
        except sqlite3.Error as error:
            log.error(
                "cannot read the days of %r: %s",
                name,
                error,
                extra=DATABASE_ERROR | {"user": name},
            )
            raise HTTPError(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"The database could not be read ({error}).",
            ) from error

    async def _export(self, what: str) -> bytes:
        # One at a time, as each takes up memory.
        async with self._exporting:
            await self.save()
            try:
                match what:
                    case "database":
                        # Not even the hash of the web UI's own password.
                        return await asyncio.to_thread(
                            self._database.copy, [PASSWORD_SETTING]
                        )
                    case "traffic":
                        return await asyncio.to_thread(export.traffic, self._database)
                    case "logs":
                        return export.logs(reversed(self._logs.entries()))
                    case _:
                        return export.activity(reversed(self._proxy.events))
            except sqlite3.Error as error:
                log.error(
                    "cannot export the %s: %s", what, error, extra=DATABASE_ERROR
                )
                raise HTTPError(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    f"The database could not be read ({error}).",
                ) from error

    async def _ask_for_restart(self, data: dict) -> None:
        """Have the machine start the containers again, with ``data`` in .env."""
        if not self._restarts:
            raise HTTPError(HTTPStatus.NOT_FOUND, "Only Docker can restart the proxy.")
        try:
            values = restart.check(data, self._docker)
        except ValueError as error:
            raise HTTPError(HTTPStatus.BAD_REQUEST, str(error)) from None
        domain = values.get("UI_DOMAIN", "")
        if domain and domain != self._docker.get("UI_DOMAIN"):
            # Catches typing errors, which could lock out who came by the old domain.
            try:
                async with asyncio.timeout(LOOKUP_TIMEOUT):
                    await asyncio.get_running_loop().getaddrinfo(domain, 443)
            except OSError:  # also when it takes too long
                raise HTTPError(
                    HTTPStatus.BAD_REQUEST,
                    f"There is no DNS entry for “{domain}” yet. Point it at this "
                    "machine first.",
                ) from None
        try:
            self._restarts.ask(values)
        except OSError as error:
            log.error(
                "cannot save the request to restart: %s", error, extra={"event": "Restart"}
            )
            raise HTTPError(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"Nothing changed: {error}."
            ) from error
        log.info("web UI: restart with %s", values, extra={"event": "Restart"})

    def _state(self) -> dict:
        proxy = self._proxy
        # Only while someone has the web UI open; see PublicAddress.
        self._public_address.keep_fresh()
        return {
            "now": time.time(),
            "public_address": self._public_address.known,
            "public_address_failed": self._public_address.failed,
            "started": proxy.started,
            "port": proxy.addresses[0][1],
            "opened": proxy.opened,
            "sent": proxy.sent,
            "received": proxy.received,
            "history": list(self._recorder.history),
            "needs_login": proxy.needs_login,
            "local": proxy.local,
            "users": sorted(self._proxy.user_names, key=str.casefold),
            "connections": [c.to_json() for c in proxy.connections.values()],
            "events": [dataclasses.asdict(event) for event in reversed(proxy.events)],
            "days": self._recorder.days,
            "usage": self._recorder.usage,
        }

    async def _find_public_address(self, data: dict) -> dict:
        """Ask a service outside for the address others reach this machine at."""
        try:
            address, asked = await self._public_address.get(data.get("again") is True)
        except OSError as error:
            log.info("cannot find the public address: %s", error)
            raise HTTPError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "No answer from the services that tell you your public address. "
                "Check that this machine can reach the internet.",
            ) from error
        return {"address": address, "asked": asked}

    async def _save_user(self, data: dict) -> None:
        name, password = text(data, "name"), text(data, "password")
        try:
            check_user(name, password)
        except ValueError as error:
            raise HTTPError(HTTPStatus.BAD_REQUEST, str(error)) from None
        replace = data.get("replace") is True
        await self.accounts.save(name, password, replace=replace)
        done = "changed the password of" if replace else "added"
        log.info("web UI: %s user %r", done, name, extra=USERS_CHANGED | {"user": name})
