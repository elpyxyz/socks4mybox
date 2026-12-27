"""The command line's options, and checking that they fit together."""

import argparse
import ipaddress
import os
from collections.abc import Sequence

from .gssapi_login import GssapiLogin
from .local import Network
from .passwords import SHORTEST_PASSWORD
from .settings import (
    CONTROL_CENTER_PORT,
    Settings,
    parse_address,
    parse_host,
    parse_networks,
    parse_port,
    without_brackets,
)
from .users import load_users

PASSWORD_VARIABLE = "SOCKS4MYBOX_UI_PASSWORD"
JOIN_CODE_VARIABLE = "SOCKS4MYBOX_JOIN_CODE"


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(without_brackets(host)).is_loopback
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


def _networks(text: str) -> tuple[Network, ...]:
    """Networks or single addresses, separated by commas; there may be none."""
    return parse_networks(text.split(","))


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
        type=parse_address,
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
        default=(),
        metavar="LIST",
        help="more addresses or networks clients cannot reach, separated by commas, "
        "such as this machine's public address if a router or Docker hides it",
    )
    parser.add_argument(
        "--users-file",
        metavar="PATH",
        help="require a login from this file of username:password lines; with "
        "--database, only read to fill a new database",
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
        "--anonymous",
        choices=("local", "anyone", "never"),
        help="who can connect without a login although there are logins: anyone if "
        "only this machine can reach the proxy (local), anyone, or nobody (default: "
        "local with --database, otherwise never)",
    )
    parser.add_argument(
        "--control-socket",
        metavar="PATH",
        help="serve the web UI's API on this Unix socket; needs --database, and "
        f"the UI password in the {PASSWORD_VARIABLE} environment variable",
    )
    parser.add_argument(
        "--database",
        metavar="PATH",
        help="keep the web UI's users, traffic and recent activity in this file, "
        "which is created if missing; needs --control-socket",
    )
    parser.add_argument(
        "--published-host",
        metavar="HOST",
        help="address Docker makes the proxy reachable at, if that is not --host; "
        "decides what --anonymous=local means",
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
        "--control-center-host",
        type=parse_host,
        default="",
        metavar="HOST",
        help="IP address or domain of a control center to report to; needs "
        "--control-center-keys, and the first time a join code in the "
        f"{JOIN_CODE_VARIABLE} environment variable",
    )
    parser.add_argument(
        "--control-center-port",
        type=parse_port,
        default=CONTROL_CENTER_PORT,
        metavar="PORT",
        help="port of the control center (default: %(default)s)",
    )
    parser.add_argument(
        "--control-center-report",
        choices=("all", "totals"),
        default="all",
        help="what to send it: users, who connects to what, traffic and settings, or "
        "only totals without any of these (default: %(default)s)",
    )
    parser.add_argument(
        "--control-center-orders",
        choices=("refuse", "allow"),
        default="refuse",
        help="whether it may add and remove users, change their passwords and end "
        "connections; it can never do more than that (default: %(default)s)",
    )
    parser.add_argument(
        "--control-center-keys",
        metavar="PATH",
        help="folder for this machine's key and certificate for the control center, "
        "which is created if missing",
    )
    parser.add_argument(
        "--control-center-tunnel",
        metavar="PATH",
        help="folder shared with socks4mybox.tunnel, which leads to the control center "
        "through WireGuard; once that works, there is no other way",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="also log dropped connections"
    )
    args = parser.parse_args(argv)
    args.settings = Settings(
        anonymous=args.anonymous or ("local" if args.database else "never"),
        allow_private=args.private_network == "allow",
        block_networks=args.block_networks,
        udp_address=args.udp_address,
        control_center_host=args.control_center_host,
        control_center_port=args.control_center_port,
        control_center_report=args.control_center_report,
        control_center_orders=args.control_center_orders,
    )
    _check_control(parser, args)
    args.local = _is_loopback(args.published_host or args.host)
    _load_logins(parser, args)
    return args


def _check_control(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Exit unless what the web UI and a control center need is there."""
    if bool(args.control_socket) != bool(args.database):
        parser.error(
            "--control-socket and --database need each other; to move users from a "
            "file into a new database, add --users-file"
        )
    if args.control_socket and not os.environ.get(PASSWORD_VARIABLE):
        parser.error(f"--control-socket needs a password in {PASSWORD_VARIABLE}")
    if args.control_socket and len(os.environ[PASSWORD_VARIABLE]) < SHORTEST_PASSWORD:
        parser.error(
            f"the web UI's password needs at least {SHORTEST_PASSWORD} characters; with "
            "Docker, it is UI_PASSWORD in .env"
        )

    if args.control_center_host and not args.control_center_keys:
        parser.error("--control-center-host needs --control-center-keys")


def _load_logins(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Set ``args.users`` and ``args.gssapi``; exit if they cannot be used or are missing."""
    args.users = None
    if args.database:
        # Users come from there, and the web UI can add the first one.
        pass
    elif args.users_file is not None:
        try:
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
    if args.anonymous and not (args.database or args.users or args.gssapi_keytab):
        parser.error("--anonymous needs --users-file, --gssapi-keytab or --database")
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
