"""Command line entry point."""

import argparse
import asyncio
import contextlib
import ipaddress
import logging
import signal
import sys
from collections.abc import Sequence

from .server import Socks5Server

MAX_CREDENTIAL_BYTES = 255


def load_users(path: str) -> dict[str, str]:
    """Read ``username:password`` lines; blank lines and # comments are skipped."""
    users: dict[str, str] = {}
    with open(path, encoding="utf-8") as file:
        for number, line in enumerate(file, 1):
            line = line.rstrip("\n")
            if not line.strip() or line.startswith("#"):
                continue
            name, _, password = line.partition(":")
            if not name or not password:
                raise ValueError(f"line {number}: expected username:password")
            if max(len(name.encode()), len(password.encode())) > MAX_CREDENTIAL_BYTES:
                raise ValueError(f"line {number}: longer than SOCKS5 allows")
            if name in users:
                raise ValueError(f"line {number}: duplicate username")
            users[name] = password
    if not users:
        raise ValueError("no users defined")
    return users


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _port(text: str) -> int:
    port = int(text)
    if not 0 <= port <= 65535:
        raise ValueError
    return port


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="socks4mybox", description="Run a SOCKS5 proxy server."
    )
    parser.add_argument(
        "--host", default="127.0.0.1", help="address to listen on (default: %(default)s)"
    )
    parser.add_argument(
        "--port", type=_port, default=1080, help="port to listen on (default: %(default)s)"
    )
    parser.add_argument(
        "--users-file",
        metavar="PATH",
        help="require a login from this file of username:password lines",
    )
    parser.add_argument(
        "--allow-anonymous",
        action="store_true",
        help="allow listening beyond this machine without logins",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="also log dropped connections"
    )
    args = parser.parse_args(argv)

    args.users = None
    if args.users_file is not None:
        try:
            args.users = load_users(args.users_file)
        except (OSError, ValueError) as error:
            parser.error(f"cannot use users file {args.users_file}: {error}")
    elif not _is_loopback(args.host) and not args.allow_anonymous:
        parser.error(
            f"listening on {args.host!r} without logins would let anyone who can reach "
            "it use this proxy; add --users-file, or --allow-anonymous if you mean it"
        )
    return args


async def _run(args: argparse.Namespace) -> None:
    server = Socks5Server(args.host, args.port, users=args.users)
    await server.start()
    for address in server.addresses:
        logging.info("listening on %s port %d", *address[:2])

    stop = asyncio.Event()
    # Windows event loops have no signal handlers; Ctrl+C still works there.
    with contextlib.suppress(NotImplementedError):
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    try:
        await stop.wait()
    finally:
        await server.close()


def main() -> None:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    try:
        asyncio.run(_run(args))
    except KeyboardInterrupt:
        pass
    except OSError as error:
        sys.exit(f"socks4mybox: {error}")


if __name__ == "__main__":
    main()
