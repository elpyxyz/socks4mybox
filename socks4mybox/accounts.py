"""Adding and removing users, for the web UI and the control center."""

import asyncio

from .database import Database, store
from .passwords import Secret
from .server import Socks5Server

USERS_CHANGED = {"event": "Users changed"}  # on the logs page; see logs.py


class UserExistsError(ValueError):
    def __init__(self, name: str) -> None:
        super().__init__(f"There is already a user “{name}”.")


class NoSuchUserError(ValueError):
    def __init__(self, name: str) -> None:
        super().__init__(f"There is no user “{name}”.")


class Accounts:
    """The users in the database and in the running proxy, always the same ones.

    ``changing`` is held from checking a change until it is made.
    """

    def __init__(
        self, proxy: Socks5Server, database: Database, changing: asyncio.Lock
    ) -> None:
        self._proxy = proxy
        self._database = database
        self._changing = changing

    async def save(
        self, name: str, password: str = "", *, hashed: str = "", replace: bool
    ) -> None:
        """Add a user, or ``replace`` the password of one. Takes checked values only.

        Raises UserExistsError or NoSuchUserError, or NotSavedError. The control center
        sends only the hash; see orders.py.
        """
        async with self._changing:
            exists = name in self._proxy.user_names
            if exists and not replace:
                raise UserExistsError(name)
            if replace and not exists:
                raise NoSuchUserError(name)
            if hashed:
                await store(self._database.save_hashed_user, name, hashed)
                self._proxy.set_user(name, Secret(hashed=hashed))
            else:
                await store(self._database.save_user, name, password)
                self._proxy.set_user(name, Secret(password=password))

    async def remove(self, name: str) -> None:
        async with self._changing:
            if name not in self._proxy.user_names:
                raise NoSuchUserError(name)
            await store(self._database.remove_user, name)
            self._proxy.remove_user(name)
