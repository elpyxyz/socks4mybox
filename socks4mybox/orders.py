"""Orders: what a control center may change on this box, if the settings allow it.

This file is the whole list. An order is one of a few fixed actions, never a command, and
every value in it is checked here again: the control center could have been taken over.
Whether it is from the control center at all is checked before, in identity.py.
The settings themselves are not on the list, so it cannot allow itself more.
"""

import logging

from .accounts import Accounts
from .passwords import check_hash
from .server import Socks5Server
from .users import check_name
from .web import HTTPError

log = logging.getLogger(__name__)


class Orders:
    """``accounts`` are the users. Without a database there are none that can change."""

    def __init__(self, proxy: Socks5Server, accounts: Accounts | None = None) -> None:
        self._proxy = proxy
        self._accounts = accounts

    @property
    def allowed(self) -> bool:
        return self._proxy.settings.control_center_orders == "allow"

    async def carry_out(self, order: dict) -> str:
        """Return what went wrong, worded for the control center's website, or ""."""
        if not self.allowed:
            return "This box does not allow it."
        try:
            await self._carry_out(order)
        except (ValueError, HTTPError) as error:
            log.warning("control center: did not carry out an order: %s", error)
            return str(error)
        return ""

    async def _carry_out(self, order: dict) -> None:
        match order:
            case {"action": "disconnect", "connection": int(number), "started": int(started)}:
                # The numbers begin again with each start of the proxy.
                if started != int(self._proxy.started) or not self._proxy.disconnect(number):
                    raise ValueError("That connection has ended already.")
                log.info("control center: disconnected connection %d", number)
            case {
                "action": "add_user" | "change_password" as action,
                "user": str(name),
                "hash": str(hashed),
            }:
                check_name(name)
                check_hash(hashed)
                replace = action == "change_password"
                await self._users().save(name, hashed=hashed, replace=replace)
                done = "changed the password of" if replace else "added"
                log.info(
                    "control center: %s user %r", done, name, extra={"event": "Users changed"}
                )
            case {"action": "remove_user", "user": str(name)}:
                await self._users().remove(name)
                log.info(
                    "control center: removed user %r", name, extra={"event": "Users changed"}
                )
            case _:
                raise ValueError("This box does not know that action. It may need an update.")

    def _users(self) -> Accounts:
        if not self._accounts:
            raise ValueError("The users of this box are in a file, which only you can change.")
        return self._accounts
