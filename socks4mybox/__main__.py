"""Command line entry point."""

import argparse
import asyncio
import contextlib
import ipaddress
import logging
import os
import signal
import sys
from collections.abc import Sequence

from .control import ControlServer
from .gssapi_login import GssapiLogin
from .local import Network
from .server import Socks5Server
from .users import load_users, read_users

PASSWORD_VARIABLE = "SOCKS4MYBOX_UI_PASSWORD"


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


def _port_range(text: str) -> range:
    first, dash, last = text.partition("-")
    ports = range(int(first), int(last if dash else first) + 1)
    if not ports or ports[0] < 1 or ports[-1] > 65535:
        raise ValueError
    return ports


def _file_mode(text: str) -> int:
    mode = int(text, 8)
    if not 0 <= mode <= 0o777:
        raise ValueError
    return mode


def _address(text: str) -> str:
    """An IP address; Docker's settings write IPv6 ones in brackets."""
    return str(ipaddress.ip_address(text.removeprefix("[").removesuffix("]")))


def _networks(text: str) -> list[Network]:
    """Networks or single addresses, separated by commas; there may be none."""
    parts = filter(None, (part.strip() for part in text.split(",")))
    return [ipaddress.ip_network(part, strict=False) for part in parts]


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
        "--udp-ports",
        type=_port_range,
        metavar="FIRST-LAST",
        help="UDP ports to relay on, one per client program using UDP "
        "(default: any free port)",
    )
    parser.add_argument(
        "--udp-address",
        type=_address,
        metavar="IP",
        help="address clients should send UDP to, if they cannot use the one this "
        "machine sees; most take 0.0.0.0 to mean the proxy's own address",
    )
    parser.add_argument(
        "--private-network",
        choices=("block", "allow"),
        default="block",
        help="whether clients can reach this machine and its local networks, or "
        "only the internet (default: %(default)s)",
    )
    parser.add_argument(
        "--block-networks",
        type=_networks,
        default=[],
        metavar="LIST",
        help="more addresses or networks clients cannot reach, separated by commas, "
        "such as this machine's public address if a router or Docker hides it",
    )
    parser.add_argument(
        "--users-file",
        metavar="PATH",
        help="require a login from this file of username:password lines",
    )
    parser.add_argument(
        "--gssapi-keytab",
        metavar="PATH",
        help="accept Kerberos logins for the service keys in this keytab; "
        "needs the gssapi package",
    )
    parser.add_argument(
        "--gssapi-principal",
        metavar="NAME",
        action="append",
        help="let only this principal, such as alice@EXAMPLE.COM, log in with "
        "Kerberos; repeat for more (default: anyone with a valid ticket)",
    )
    parser.add_argument(
        "--gssapi-allow-unprotected",
        action="store_true",
        help="also accept Kerberos clients that send everything after the login "
        "unencrypted, as curl does",
    )
    parser.add_argument(
        "--allow-anonymous",
        action="store_true",
        help="allow listening beyond this machine without logins",
    )
    parser.add_argument(
        "--control-socket",
        metavar="PATH",
        help="serve the web UI's API on this Unix socket; needs --users-file, and "
        f"the UI password in the {PASSWORD_VARIABLE} environment variable",
    )
    parser.add_argument(
        "--control-socket-mode",
        type=_file_mode,
        default=0o600,
        metavar="MODE",
        help="permissions of that socket, such as 660 to let the web server's group "
        "connect (default: 600, only the account the proxy runs as)",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="also log dropped connections"
    )
    args = parser.parse_args(argv)
    args.allow_private = args.private_network == "allow"

    args.users = None
    if args.users_file is not None:
        try:
            if args.control_socket:
                # The web UI can add the first user, so the file may not exist yet.
                args.users = read_users(args.users_file, missing_ok=True)
            else:
                args.users = load_users(args.users_file)
        except (OSError, ValueError) as error:
            parser.error(f"cannot use users file {args.users_file}: {error}")
    elif (
        args.gssapi_keytab is None
        and not _is_loopback(args.host)
        and not args.allow_anonymous
    ):
        parser.error(
            f"listening on {args.host!r} without logins would let anyone who can reach "
            "it use this proxy; add --users-file or --gssapi-keytab, or "
            "--allow-anonymous if you mean it"
        )
    args.gssapi = None
    if args.gssapi_keytab is not None:
        try:
            args.gssapi = GssapiLogin(
                args.gssapi_keytab,
                principals=args.gssapi_principal,
                allow_unprotected=args.gssapi_allow_unprotected,
            )
        except ValueError as error:
            parser.error(f"cannot use --gssapi-keytab: {error}")
    elif args.gssapi_principal or args.gssapi_allow_unprotected:
        parser.error("the other --gssapi options need --gssapi-keytab")
    if args.control_socket:
        if args.users_file is None:
            parser.error("--control-socket needs --users-file")
        if not os.environ.get(PASSWORD_VARIABLE):
            parser.error(f"--control-socket needs a password in {PASSWORD_VARIABLE}")
    return args


async def _run(args: argparse.Namespace) -> None:
    server = Socks5Server(
        args.host,
        args.port,
        users=args.users,
        gssapi=args.gssapi,
        udp_ports=args.udp_ports,
        udp_address=args.udp_address,
        allow_private=args.allow_private,
        block_networks=args.block_networks,
    )
    await server.start()
    for address in server.addresses:
        logging.info("listening on %s port %d", *address[:2])

    control = None
    if args.control_socket:
        password = os.environ[PASSWORD_VARIABLE]
        control = ControlServer(server, args.users, args.users_file, password)
        await control.start(args.control_socket, args.control_socket_mode)
        logging.info("web UI API on %s", args.control_socket)

    stop = asyncio.Event()
    # Windows event loops have no signal handlers; Ctrl+C still works there.
    with contextlib.suppress(NotImplementedError):
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    try:
        await stop.wait()
    finally:
        if control:
            await control.close()
        await server.close()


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
    try:
        asyncio.run(_run(args))
    except KeyboardInterrupt:
        pass
    except OSError as error:
        sys.exit(f"socks4mybox: {error}")


if __name__ == "__main__":
    main()
