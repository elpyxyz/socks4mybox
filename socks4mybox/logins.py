"""How a client logs in: which way, and whether it may."""

import asyncio
import logging
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from weakref import WeakValueDictionary

from . import protocol
from .gssapi_login import GssapiLogin, LoginRefused, Reader, Writer
from .limits import LoginThrottle, network
from .passwords import NOBODY, Secret
from .protocol import Method
from .records import Event

log = logging.getLogger(__name__)
LOGIN_REFUSED = {"event": "Login refused"}  # on the logs page; see logs.py

# Each takes a processor core and 16 MB while it checks a password.
PASSWORD_CHECKERS = 2


@dataclass(frozen=True)
class Login:
    """A client that was let in, and the streams to go on with."""

    reader: Reader
    writer: Writer
    username: str | None = None  # None without a login
    # What the password matched, if there was one.
    secret: Secret | None = None


class Logins:
    """Who may log in: ``users`` with their passwords, and ``gssapi``, or None for each
    that is not in use. ``on_refused`` gets an event for each client turned away."""

    def __init__(
        self,
        users: Mapping[str, str | Secret] | None,
        gssapi: GssapiLogin | None,
        on_refused: Callable[[Event], None],
    ) -> None:
        self._takes_passwords = users is not None
        self._users = {
            name.encode(): (
                password if isinstance(password, Secret) else Secret(password=password)
            )
            for name, password in (users or {}).items()
        }
        self._gssapi = gssapi
        self._on_refused = on_refused
        self._wrong_passwords = 0  # see configure
        self._wrong_logins = LoginThrottle()
        self._password_checkers = ThreadPoolExecutor(PASSWORD_CHECKERS, "password")
        self._checking: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    def close(self) -> None:
        self._password_checkers.shutdown(wait=False, cancel_futures=True)

    def configure(self, wrong_passwords: int) -> None:
        self._wrong_passwords = wrong_passwords
        self._wrong_logins.configure(wrong_passwords)

    @property
    def in_use(self) -> bool:
        """Whether there is any way to log in, even if there are no users yet."""
        return self._takes_passwords or self._gssapi is not None

    @property
    def user_names(self) -> set[str]:
        return {name.decode() for name in self._users}

    def set_user(self, name: str, secret: Secret) -> None:
        self._users[name.encode()] = secret
        self._wrong_logins = LoginThrottle(self._wrong_passwords)

    def remove_user(self, name: str) -> None:
        del self._users[name.encode()]

    def is_valid(self, login: Login, needed: bool) -> bool:
        """Whether it still counts. It does not if the user was removed or given a new
        password since then, or if a login is ``needed`` now and there was none."""
        if login.username is None:
            return not needed
        if login.secret is None:
            return True  # a Kerberos login
        return self._users.get(login.username.encode()) is login.secret

    async def log_in(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        peer: str,
        needed: bool,
    ) -> Login | None:
        """Let the client log in, or go without if that is not ``needed``."""
        match await self._choose_method(reader, writer, peer, needed):
            case Method.GSSAPI:
                return await self._log_in_gssapi(reader, writer, peer)
            case Method.PASSWORD:
                return await self._log_in_password(reader, writer, peer)
            case Method.NO_AUTH:
                return Login(reader, writer)
        return None

    async def _choose_method(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        peer: str,
        needed: bool,
    ) -> Method | None:
        """Tell the client which method to use, if it offers one we accept."""
        accepted = []
        if self._gssapi is not None:
            accepted.append(Method.GSSAPI)
        # Without users it can only fail, so rather not if there is another way.
        if self._takes_passwords and (self._users or needed):
            accepted.append(Method.PASSWORD)
        # Last, as programs that have a login mostly offer to go without it too.
        if not needed:
            accepted.append(Method.NO_AUTH)
        offered = await protocol.read_methods(reader)
        for method in accepted:
            if method in offered:
                writer.write(bytes([protocol.VERSION, method]))
                await writer.drain()
                return method
        log.info(
            "%s: offered no acceptable authentication method", peer, extra=LOGIN_REFUSED
        )
        self._on_refused(Event("login", peer, detail="did not offer a login"))
        writer.write(bytes([protocol.VERSION, Method.NONE_ACCEPTABLE]))
        await writer.drain()
        return None

    async def _log_in_gssapi(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> Login | None:
        assert self._gssapi  # or this method is not accepted
        try:
            accepted = await self._gssapi.accept(reader, writer)
        except LoginRefused as error:
            log.warning(
                "%s: GSSAPI login failed for %r: %s",
                peer,
                error.principal,
                error,
                extra=LOGIN_REFUSED | {"user": error.principal, "private": True},
            )
            self._on_refused(
                Event("login", peer, error.principal, detail="GSSAPI login refused")
            )
            return None
        # From here on everything is wrapped as agreed.
        principal, wrapped_reader, wrapped_writer = accepted
        return Login(wrapped_reader, wrapped_writer, principal)

    async def _log_in_password(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str
    ) -> Login | None:
        username, password = await protocol.read_login(reader)
        client = writer.get_extra_info("peername")[0]
        secret = self._users.get(username)
        blocked = self._wrong_logins.refuses(client, username, password)
        accepted = (
            secret is not None and not blocked and secret.matches_known(password)
        )
        if not accepted:
            # One at a time per client, so that guessing does not hold up the others.
            lock = self._checking.setdefault(network(client), asyncio.Lock())
            async with lock:
                # Again, as guesses sent all at once have been counted since.
                blocked = self._wrong_logins.refuses(client, username, password)
                # Check for unknown users too, so timing does not reveal who exists.
                known = NOBODY if secret is None or blocked else secret
                accepted = await self._matches(known, password)
                # Counted by name too: others behind the same address keep their access.
                if not accepted and not blocked and username in self._users:
                    self._wrong_logins.failed(client, username, password)
        writer.write(bytes([protocol.LOGIN_VERSION, 0 if accepted else 1]))
        await writer.drain()
        name = username.decode(errors="replace")
        if not accepted:
            detail = "too many wrong logins" if blocked else "wrong login"
            log.warning(
                "%s: login failed for %r: %s",
                peer,
                name,
                detail,
                # The name can be anything, such as a password typed in the wrong place.
                extra=LOGIN_REFUSED
                | {"user": name, "private": username not in self._users},
            )
            self._on_refused(Event("login", peer, name, detail=detail))
            return None
        return Login(reader, writer, name, secret)

    async def _matches(self, secret: Secret, password: bytes) -> bool:
        # A program that opens many connections at once needs only one slow check.
        if secret.matches_known(password):
            return True
        return await asyncio.get_running_loop().run_in_executor(
            self._password_checkers, secret.matches, password
        )
