"""The settings the web UI can change while the proxy runs."""

import ipaddress
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from .local import Network

# So that all connections together fit in the 512 MB the container may use by default;
# see streams.py for how much one can take.
MOST_CONNECTIONS = 750
FEWEST_WRONG_PASSWORDS, MOST_WRONG_PASSWORDS = 3, 100
# Every address a client asks for is compared with each of them.
MOST_BLOCKED_NETWORKS = 200
# The one for HTTPS, which is how a control center is reached.
CONTROL_CENTER_PORT = 443

LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
# Unlike a domain on the internet it may be one word, such as a machine's name on the
# local network. The last part starts with a letter, so 192.168.1 is not a name.
_HOST_NAME = re.compile(rf"({LABEL}\.)*[a-z]([a-z0-9-]{{0,61}}[a-z0-9])?")


def most_connections(megabytes: int) -> int:
    """How many fit in that much memory: 750 take 400 MB, and the rest 112 MB."""
    return max(1, (megabytes - 112) * MOST_CONNECTIONS // 400)


def without_brackets(host: str) -> str:
    """In .env and Docker's settings, IPv6 addresses are in brackets."""
    return host.removeprefix("[").removesuffix("]")


def parse_address(text: str) -> str:
    """An IP address, which may be in brackets."""
    return str(ipaddress.ip_address(without_brackets(text.strip())))


def parse_host(text: str) -> str:
    """An IP address or a domain name to connect to; "" is none. Raises ValueError."""
    host = text.strip().lower().removesuffix(".")
    if not host:
        return ""
    try:
        address = ipaddress.ip_address(without_brackets(host))
    except ValueError:
        if len(host) <= 253 and _HOST_NAME.fullmatch(host):
            return host
    else:
        # The part after % can be any text, and means something on one machine only.
        scoped = getattr(address, "scope_id", None)
        if not (scoped or address.is_unspecified or address.is_multicast):
            return str(address)
    raise ValueError(
        f"“{text}” is not an address to connect to. Use an IP address or a domain, such "
        "as control.example.com, without https:// and without the port."
    )


def parse_port(text: str) -> int:
    """A port to connect to. Raises ValueError."""
    if not re.fullmatch("[0-9]{1,5}", text) or not 1 <= int(text) <= 65535:
        raise ValueError(f"“{text}” is not a port. It must be between 1 and 65535.")
    return int(text)


def parse_networks(parts: Iterable[str]) -> tuple[Network, ...]:
    """Networks or single addresses; empty parts are skipped."""
    found: dict[Network, None] = {}
    for part in filter(None, map(str.strip, parts)):
        try:
            found[ipaddress.ip_network(part, strict=False)] = None
        except ValueError:
            raise ValueError(f"“{part}” is not an IP address or network.") from None
    return tuple(found)


@dataclass(frozen=True)
class Settings:
    """Whom clients can reach, how much they can do, and whom the proxy reports to."""

    # Who can connect without a login: "local" is everyone if only this machine can
    # reach the proxy and nobody otherwise, "anyone" is everyone, "never" is nobody.
    anonymous: str = "local"
    allow_private: bool = False
    block_networks: tuple[Network, ...] = ()
    udp_address: str | None = None
    connections_per_user: int = 500
    connections_in_total: int = MOST_CONNECTIONS
    wrong_passwords: int = 10  # a minute
    # Where the website that watches many proxies is; "" is nowhere. See agent.py.
    control_center_host: str = ""
    control_center_port: int = CONTROL_CENTER_PORT
    # "all" is what the web UI shows, "totals" has nothing about any one user.
    control_center_report: str = "all"
    # Whether it may change users and end connections, which is all it can: "allow" or
    # "refuse". See orders.py.
    control_center_orders: str = "refuse"

    def to_json(self) -> dict:
        return {
            "anonymous": self.anonymous,
            "private_network": "allow" if self.allow_private else "block",
            "block_networks": [
                str(network[0] if network.num_addresses == 1 else network)
                for network in self.block_networks
            ],
            "udp_address": self.udp_address or "",
            "connections_per_user": self.connections_per_user,
            "connections_in_total": self.connections_in_total,
            "wrong_passwords": self.wrong_passwords,
            "control_center_host": self.control_center_host,
            "control_center_port": self.control_center_port,
            "control_center_report": self.control_center_report,
            "control_center_orders": self.control_center_orders,
        }

    def changed(self, data: Mapping, most: int = MOST_CONNECTIONS) -> "Settings":
        """Return these with the ones in ``data``, which is like ``to_json()``.

        ``most`` is how many connections there is memory for.
        Raises ValueError, worded for the web UI, for what they cannot be.
        """
        new = {}
        for name, value in data.items():
            match name, value:
                case "anonymous", "local" | "anyone" | "never":
                    new[name] = value
                case "private_network", "allow" | "block":
                    new["allow_private"] = value == "allow"
                case "block_networks", list() if all(isinstance(v, str) for v in value):
                    new[name] = parse_networks(value)
                    if len(new[name]) > MOST_BLOCKED_NETWORKS:
                        raise ValueError(
                            f"At most {MOST_BLOCKED_NETWORKS} addresses can be blocked. "
                            "Use networks, such as 203.0.113.0/24, for more."
                        )
                case "udp_address", str():
                    try:
                        new[name] = parse_address(value) if value.strip() else None
                    except ValueError:
                        raise ValueError(f"“{value}” is not an IP address.") from None
                case "connections_per_user" | "connections_in_total", int() if (
                    not isinstance(value, bool)
                ):
                    if not 1 <= value <= most:
                        raise ValueError(f"Connections must be between 1 and {most}.")
                    new[name] = value
                case "wrong_passwords", int() if not isinstance(value, bool):
                    if not FEWEST_WRONG_PASSWORDS <= value <= MOST_WRONG_PASSWORDS:
                        raise ValueError(
                            "Wrong passwords must be between "
                            f"{FEWEST_WRONG_PASSWORDS} and {MOST_WRONG_PASSWORDS}."
                        )
                    new[name] = value
                case "control_center_host", str():
                    new[name] = parse_host(value)
                case "control_center_port", int() if not isinstance(value, bool):
                    new[name] = parse_port(str(value))
                case ("control_center_report", "all" | "totals") | (
                    "control_center_orders",
                    "allow" | "refuse",
                ):
                    new[name] = value
                case _:
                    raise ValueError(f"“{name}” cannot be set to that.")
        settings = replace(self, **new)
        if settings.connections_per_user > settings.connections_in_total:
            raise ValueError(
                "One user cannot have more connections than all users in total."
            )
        return settings
