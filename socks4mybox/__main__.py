"""Command line entry point: starts everything and stops it again."""

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import sys
from collections.abc import Mapping

from .agent import Agent
from .control import ControlServer
from .database import Database, DatabaseError
from .logs import LogBook
from .machine import Machine
from .options import JOIN_CODE_VARIABLE, PASSWORD_VARIABLE, parse_args
from .orders import Orders
from .passwords import SHORTEST_PASSWORD
from .restart import RestartRequests
from .server import Socks5Server
from .system import System
from .users import read_users
from .wireguard import WireGuard

DOCKER_PREFIX = "SOCKS4MYBOX_SHOW_"
# What the logs page calls the start; see logs.py.
STARTED = {"event": "Proxy started"}


def _warn_of_short_passwords(users: Mapping[str, str]) -> None:
    """Only a warning, so that programs that use such a login go on working."""
    for name, password in users.items():
        if len(password) < SHORTEST_PASSWORD:
            logging.warning(
                "the password of %r is easy to guess, as it has fewer than %d characters",
                name,
                SHORTEST_PASSWORD,
            )


def open_database(path: str, users_file: str | None) -> Database:
    """Open it, or create it with the users of the file, if there is one."""

    def first_users() -> dict[str, str]:
        users = read_users(users_file, missing_ok=True) if users_file else {}
        logging.info("creating %s with %d users", path, len(users))
        _warn_of_short_passwords(users)
        return users

    database = Database(path, first_users)
    if users_file and os.path.exists(users_file):
        logging.warning(
            "%s is not used any more, as its users are in %s, but still has "
            "passwords in plain text; delete it once your logins work",
            users_file,
            path,
        )
    return database


def _docker_settings() -> dict[str, str]:
    """What compose.yaml passes on from .env only for the web UI to show."""
    return {
        name.removeprefix(DOCKER_PREFIX): value
        for name, value in os.environ.items()
        if name.startswith(DOCKER_PREFIX)
    }


async def _run(
    args: argparse.Namespace, database: Database | None, logs: LogBook
) -> None:
    server = Socks5Server(
        args.host,
        args.port,
        users=database.users() if database else args.users,
        gssapi=args.gssapi,
        local=args.local,
        udp_ports=args.udp_ports,
        settings=args.settings,
    )
    control = None
    if database:
        # Before the first client can connect, as this brings back settings made in
        # the web UI.
        docker = _docker_settings()
        control = ControlServer(
            server,
            database,
            os.environ[PASSWORD_VARIABLE],
            docker=docker,
            restarts=RestartRequests(os.path.dirname(args.database)) if docker else None,
            logs=logs,
        )
    agent = None
    if args.control_center_keys:
        # Before the first client too, as this decides what the logs keep private.
        code = os.environ.get(JOIN_CODE_VARIABLE, "")
        orders = Orders(server, control.accounts if control else None)
        tunnel = args.control_center_tunnel
        wireguard = WireGuard(tunnel) if tunnel else None
        # Only in Docker, which is where the way through WireGuard is.
        data = os.path.dirname(args.database) if tunnel and args.database else None
        machine = Machine(os.path.join(data, "machine")) if data else None
        system = System(os.path.join(data, "os-release")) if data else None
        agent = Agent(
            server,
            args.control_center_keys,
            code,
            database=database,
            orders=orders,
            logs=logs,
            wireguard=wireguard,
            machine=machine,
            system=system,
        )

    await server.start()
    for address in server.addresses:
        logging.info("listening on %s port %d", *address[:2], extra=STARTED)

    if control:
        await control.start(args.control_socket, args.control_socket_mode)
        logging.info("web UI API on %s", args.control_socket, extra=STARTED)

    if agent:
        reporting = asyncio.create_task(agent.run())

    stop = asyncio.Event()
    # Windows event loops have no signal handlers; Ctrl+C still works there.
    with contextlib.suppress(NotImplementedError):
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    try:
        await stop.wait()
    finally:
        if agent:
            reporting.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reporting
        if control:
            await control.close()
        await server.close()
        if control:
            await control.save()
        if agent:
            await agent.finish()


def _allow_many_files() -> None:
    """Connections count as open files, of which 1024 is a usual limit."""
    try:
        import resource
    except ImportError:  # Windows, which has no such limit
        return
    _, most = resource.getrlimit(resource.RLIMIT_NOFILE)
    with contextlib.suppress(OSError, ValueError):
        resource.setrlimit(resource.RLIMIT_NOFILE, (most, most))


def main() -> None:
    args = parse_args()
    _allow_many_files()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    logs = LogBook()
    logging.getLogger().addHandler(logs)
    _warn_of_short_passwords(args.users or {})
    database = None
    try:
        if args.database:
            database = open_database(args.database, args.users_file)
        asyncio.run(_run(args, database, logs))
    except KeyboardInterrupt:
        pass
    except DatabaseError as error:
        sys.exit(f"socks4mybox: cannot use database {args.database}: {error}")
    except (OSError, ValueError) as error:
        sys.exit(f"socks4mybox: {error}")
    finally:
        if database:
            database.close()


if __name__ == "__main__":
    main()
