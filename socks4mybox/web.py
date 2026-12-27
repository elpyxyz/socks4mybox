"""Reading a request of the web UI, and what can go wrong with one."""

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie

from .database import DATABASE_ERROR

log = logging.getLogger(__name__)

MAX_BODY = 16 * 1024


class HTTPError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


async def read_request(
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


def text(data: dict, name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str):
        raise HTTPError(HTTPStatus.BAD_REQUEST, f"“{name}” must be text.")
    return value


def visitor_address(headers: dict[str, str]) -> str:
    """The browser's address, as Caddy says."""
    return headers.get("x-real-ip", "")


def read_cookie(headers: dict[str, str], name: str) -> str:
    try:
        cookie = SimpleCookie(headers.get("cookie", "")).get(name)
    except CookieError:
        return ""
    return cookie.value if cookie else ""


def make_cookie(name: str, token: str, seconds: int, headers: dict[str, str]) -> str:
    cookie = f"{name}={token}; Path=/api; Max-Age={seconds}; HttpOnly; SameSite=Strict"
    # Set by Caddy when the browser came over HTTPS.
    if headers.get("x-forwarded-proto") == "https":
        cookie += "; Secure"
    return cookie


async def store(change: Callable[..., None], *values: object) -> None:
    """Save a change; raise HTTPError if that fails.

    Do this before anything else, so that a full disk leaves everything as it was. It
    runs in a thread, so that hashing or a slow disk does not hold up the traffic.
    """
    try:
        await asyncio.to_thread(change, *values)
    except sqlite3.Error as error:
        log.error("cannot save to the database: %s", error, extra=DATABASE_ERROR)
        raise HTTPError(
            HTTPStatus.INTERNAL_SERVER_ERROR,
            f"Nothing changed: the database could not be written ({error}).",
        ) from error
