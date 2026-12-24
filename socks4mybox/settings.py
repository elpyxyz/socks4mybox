"""The settings the web UI can change while the proxy runs."""

import ipaddress
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from .local import Network

# So that all connections together fit in the memory the container may use; see
# server.py for how much one can take.
MOST_CONNECTIONS = 750
# Every address a client asks for is compared with each of them.
MOST_BLOCKED_NETWORKS = 200


def parse_address(text: str) -> str:
    """An IP address; Docker's settings write IPv6 ones in brackets."""
    return str(ipaddress.ip_address(text.strip().removeprefix("[").removesuffix("]")))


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
    """Whom clients can reach, and how many connections they can have."""

    allow_private: bool = False
    block_networks: tuple[Network, ...] = ()
    udp_address: str | None = None
    connections_per_user: int = 500
    connections_in_total: int = MOST_CONNECTIONS

    def to_json(self) -> dict:
        return {
            "private_network": "allow" if self.allow_private else "block",
            "block_networks": [
                str(network[0] if network.num_addresses == 1 else network)
                for network in self.block_networks
            ],
            "udp_address": self.udp_address or "",
            "connections_per_user": self.connections_per_user,
            "connections_in_total": self.connections_in_total,
        }

    def changed(self, data: Mapping) -> "Settings":
        """Return these with the ones in ``data``, which is like ``to_json()``.

        Raises ValueError, worded for the web UI, for what they cannot be.
        """
        new = {}
        for name, value in data.items():
            match name, value:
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
                    if not 1 <= value <= MOST_CONNECTIONS:
                        raise ValueError(
                            f"Connections must be between 1 and {MOST_CONNECTIONS}."
                        )
                    new[name] = value
                case _:
                    raise ValueError(f"“{name}” cannot be set to that.")
        settings = replace(self, **new)
        if settings.connections_per_user > settings.connections_in_total:
            raise ValueError(
                "One user cannot have more connections than all users in total."
            )
        return settings
