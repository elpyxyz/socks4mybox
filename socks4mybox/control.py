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
from .accounts import Accounts
from .database import DATABASE_ERROR, Database
from .logs import LogBook
from .passwords import Secret, check_new_password, hash_password
from .public_address import PublicAddress
from .recorder import Recorder
from .restart import DEFAULT_MEMORY, RestartRequests
from .server import Socks5Server
from .sessions import KNOWN_COOKIE, SESSION_SECONDS, Sessions
from .settings import Settings, most_connections
from .users import check_user
from .web import HTTPError, make_cookie, read_cookie, read_request, store, text

log = logging.getLogger(__name__)
# What the logs page calls these; see logs.py.
SETTINGS_CHANGED = {"event": "Settings changed"}
USERS_CHANGED = {"event": "Users changed"}

COOKIE = "socks4mybox"
KNOWN_SECONDS = 365 * 24 * 60 * 60
READ_TIMEOUT = 10
LOOKUP_TIMEOUT = 5
# Its name in the database, next to those of the proxy's settings.
PASSWORD_SETTING = "ui_password"


class ControlServer:
    """The API, and the settings it changes. Each other task has a file of its own.

    Settings changed in the web UI are kept in the database and replace those the
    proxy was started with, including ``password``. If one it is started with is
    another one than when it was changed, that is the later change, and counts.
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
        self._memory = int(docker.get("PROXY_MEMORY") or DEFAULT_MEMORY)
        self._most_connections = most_connections(self._memory)
        self._started_with = proxy.settings
        self._defaults = self._fitting(proxy.settings)
        self._default_password = password
        self._sessions = Sessions(Secret(password=password))
        # Held from checking a change until it is made.
        self._changing = asyncio.Lock()
        self.accounts = Accounts(proxy, database, self._changing)
        self._exporting = asyncio.Lock()
        self._restore_settings()
        self._public_address = public_address or PublicAddress()
        self._server: asyncio.Server | None = None

    def _fitting(self, settings: Settings) -> Settings:
        """With no more connections than there is memory for."""
        most = min(settings.connections_in_total, self._most_connections)
        return dataclasses.replace(
            settings,
            connections_in_total=most,
            connections_per_user=min(settings.connections_per_user, most),
        )

    def _configure(self, settings: Settings) -> None:
        self._proxy.configure(settings)
        self._sessions.configure(settings.wrong_passwords)

    def _restore_settings(self) -> None:
        saved = self._database.settings()
        outdated = []
        if change := saved.pop(PASSWORD_SETTING, None):
            hashed, instead_of = change
            if Secret(hashed=instead_of).matches(self._default_password.encode()):
                self._sessions.password = Secret(hashed=hashed)
                log.info("using the web UI password set in the web UI", extra=SETTINGS_CHANGED)
            else:
                outdated.append(PASSWORD_SETTING)
        # Not the defaults that fit in the memory: another memory limit is no change
        # of these settings.
        started_with = self._started_with.to_json()
        fitting = self._defaults.to_json()
        changes = {}
        for name, (value, instead_of) in saved.items():
            # Older versions did save the fitting ones.
            if name in fitting and json.loads(instead_of) in (
                started_with[name],
                fitting[name],
            ):
                changes[name] = json.loads(value)
                if name.startswith("connections_"):
                    # There may have been more memory then.
                    changes[name] = min(changes[name], self._most_connections)
            else:
                outdated.append(name)
        try:
            self._configure(self._defaults.changed(changes, self._most_connections))
        except ValueError as error:
            # Such as two limits that no longer go together.
            log.warning(
                "not using the settings made in the web UI: %s", error, extra=SETTINGS_CHANGED
            )
            self._configure(self._defaults)
            outdated += changes
        else:
            if changes:
                log.info(
                    "using settings made in the web UI: %s",
                    ", ".join(changes),
                    extra=SETTINGS_CHANGED,
                )
        if outdated:
            log.info(
                "changed outside the web UI since: %s",
                ", ".join(outdated),
                extra=SETTINGS_CHANGED,
            )
            self._database.save_settings(dict.fromkeys(outdated))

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
        extra = []
        try:
            async with asyncio.timeout(READ_TIMEOUT):
                method, path, headers, body = await read_request(reader)
            status, answer, extra = await self._route(method, path, headers, body)
        except HTTPError as error:
            status, answer = error.status, {"error": str(error)}
        except (TimeoutError, asyncio.IncompleteReadError, OSError):
            writer.close()
            return
        except Exception:
            log.exception("web UI request failed", extra={"event": "Unexpected error"})
            status = HTTPStatus.INTERNAL_SERVER_ERROR
            answer = {"error": "The proxy hit an unexpected error. See its log."}

        content, kind = answer, "application/octet-stream"
        if not isinstance(answer, bytes):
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
        hashed, instead_of = await asyncio.gather(
            asyncio.to_thread(hash_password, new),
            asyncio.to_thread(hash_password, self._default_password),
        )
        await store(
            self._database.save_settings, {PASSWORD_SETTING: (hashed, instead_of)}
        )
        self._sessions.password = Secret(password=new)
        self._sessions.end_others(token)
        log.info("web UI: password changed", extra=SETTINGS_CHANGED)

    def _settings(self) -> dict:
        settings = self._proxy.settings
        return {
            "settings": settings.to_json(),
            "defaults": self._defaults.to_json(),
            "most_connections": self._most_connections,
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

    async def _save_settings(self, data: dict) -> None:
        """Change the settings in ``data`` and leave the others."""
        if data.get("udp_address") == "":
            # In Docker, the proxy's own guess would be wrong.
            data = {**data, "udp_address": self._defaults.udp_address or ""}
        try:
            settings = self._proxy.settings.changed(data, self._most_connections)
        except ValueError as error:
            raise HTTPError(HTTPStatus.BAD_REQUEST, str(error)) from None
        before = self._proxy.settings.to_json()
        defaults = self._defaults.to_json()
        started_with = self._started_with.to_json()
        await store(
            self._database.save_settings,
            {
                name: None
                if value == defaults[name]
                else (json.dumps(value), json.dumps(started_with[name]))
                for name, value in settings.to_json().items()
                # What is saved can be more than there is memory for now.
                if value != before[name]
            },
        )
        self._configure(settings)
        for name, value in settings.to_json().items():
            if value != before[name]:
                log.info(
                    "web UI: changed %s from %r to %r",
                    *(name, before[name], value),
                    extra=SETTINGS_CHANGED,
                )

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
