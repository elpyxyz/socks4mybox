"""Sending a request to the control center, and reading its answer."""

import asyncio
import contextlib
import json
import ssl

from .records import format_address

# Long enough for a big report over a slow line.
REQUEST_TIMEOUT = 60
MAX_ANSWER = 64 * 1024


class Refused(Exception):
    """The control center answered with an error."""


async def ask(
    address: tuple[str, int],
    tls: ssl.SSLContext,
    method: str,
    path: str,
    data: dict | None = None,
    through: str | None = None,
) -> bytes:
    """Send a request and return the body of the answer.

    In HTTP/1.0, in which an answer is simply all there is until the end. It ignores
    the system's proxy settings, and follows no redirects. ``through`` is a Unix socket
    that leads there.
    """
    host, port = address
    body = b"" if data is None else json.dumps(data).encode()
    head = (
        f"{method} {path} HTTP/1.0\r\nHost: {format_address(address)}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
    )
    async with asyncio.timeout(REQUEST_TIMEOUT):
        reader, writer = await (
            asyncio.open_unix_connection(through, ssl=tls, server_hostname=host)
            if through
            else asyncio.open_connection(host, port, ssl=tls, server_hostname=host)
        )
        try:
            writer.write(head.encode() + body)
            await writer.drain()
            answer = b""
            while chunk := await reader.read(MAX_ANSWER):
                answer += chunk
                if len(answer) > MAX_ANSWER:
                    raise Refused("it sent too much")
        finally:
            with contextlib.suppress(OSError):
                writer.close()
    if not answer:
        # As when it does not accept the certificate, which TLS 1.3 finds out this late.
        raise Refused("it hung up, perhaps because it does not accept this box's certificate")
    answer_head, _, content = answer.partition(b"\r\n\r\n")
    status = answer_head.split(b"\r\n")[0].split(b" ")
    if len(status) < 2 or not status[0].startswith(b"HTTP/1.") or not status[1].isdigit():
        raise Refused("it did not answer in HTTP")
    if status[1] != b"200":
        raise Refused(f"it refused {path} with status {int(status[1])}")
    return content


def certificate_in(answer: bytes) -> str:
    try:
        certificate = json.loads(answer)["certificate"]
    except (ValueError, KeyError, TypeError, RecursionError):
        certificate = None
    if not isinstance(certificate, str):
        raise Refused("it did not send a certificate")
    return certificate
