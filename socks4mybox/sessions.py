"""Who is logged in to the web UI, and checking its password."""

import asyncio
import logging
import secrets
import time
from collections import deque
from http import HTTPStatus

from .limits import LoginThrottle
from .passwords import Secret
from .web import HTTPError, read_cookie, visitor_address

log = logging.getLogger(__name__)
WEB_UI_LOGIN = {"event": "Web UI login"}  # on the logs page; see logs.py

# Marks a browser that has logged in before; see check_password.
KNOWN_COOKIE = "socks4mybox-known"
KNOWN_KEPT = 100
SESSION_SECONDS = 12 * 60 * 60
# For all visitors together, this many times what one may get wrong.
WRONG_LOGINS_IN_TOTAL = 10


class Sessions:
    """Sessions last until the proxy stops, or for ``SESSION_SECONDS``."""

    def __init__(self, password: Secret) -> None:
        self.password = password
        # When each session ends, by its token.
        self._ends: dict[str, float] = {}
        self._known: deque[str] = deque(maxlen=KNOWN_KEPT)
        self._checking = asyncio.Lock()
        self._wrong_logins = LoginThrottle()
        self._wrong_in_total = LoginThrottle()

    def configure(self, wrong_passwords: int) -> None:
        self._wrong_logins.configure(wrong_passwords)
        self._wrong_in_total.configure(wrong_passwords * WRONG_LOGINS_IN_TOTAL)

    def is_open(self, token: str) -> bool:
        return self._ends.get(token, 0) >= time.time()

    def end(self, token: str) -> None:
        self._ends.pop(token, None)

    def end_others(self, token: str) -> None:
        self._ends = {t: end for t, end in self._ends.items() if t == token}

    async def log_in(self, password: str, headers: dict[str, str]) -> tuple[str, str]:
        """Check the password; return tokens for the session and for the browser."""
        known = await self.check_password(password, headers)
        now = time.time()
        self._ends = {t: end for t, end in self._ends.items() if end > now}
        token = secrets.token_urlsafe(32)
        self._ends[token] = now + SESSION_SECONDS
        if not known:
            known = secrets.token_urlsafe(32)
            self._known.append(known)
        log.info("web UI: login from %r", visitor_address(headers), extra=WEB_UI_LOGIN)
        return token, known

    async def check_password(self, password: str, headers: dict[str, str]) -> str:
        """Raise HTTPError unless it is right; return the browser's token, if any.

        Wrong passwords are counted by visitor, but Docker can make all visitors
        look like one. So a browser that has logged in before is counted by
        itself, and others cannot use up its attempts. It also takes them more to
        lock out anyone if the password is a strong one; see LoginThrottle.

        Who connects to the socket directly can claim to be any visitor, so there is
        a limit for all of them together as well.
        """
        known = read_cookie(headers, KNOWN_COOKIE)
        if known not in self._known:
            known = ""
        visitor = known or visitor_address(headers)
        given = password.encode(errors="replace")
        # One at a time, so that guesses sent all at once are all counted.
        async with self._checking:
            if self._wrong_logins.refuses(visitor, None, given) or (
                not known and self._wrong_in_total.refuses("", None, given)
            ):
                raise HTTPError(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    "Too many attempts. Wait a minute, then try again.",
                )
            right = self.password.matches_known(given)
            if not right and not self.password.known:
                # Only until the first login after a start.
                right = await asyncio.to_thread(self.password.matches, given)
            if not right:
                log.warning(
                    "web UI: wrong password from %r",
                    visitor_address(headers),
                    extra=WEB_UI_LOGIN,
                )
                self._wrong_logins.failed(visitor, None, given)
                if not known:
                    self._wrong_in_total.failed("", None, given)
                raise HTTPError(HTTPStatus.FORBIDDEN, "That password is not right.")
        return known
