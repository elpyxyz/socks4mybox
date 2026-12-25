"""The settings the web UI can change while the proxy runs."""

import ipaddress
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from .local import Network

# So that all connections together fit in the 512 MB the container may use by default;
# see server.py for how much one can take.
MOST_CONNECTIONS = 750
FEWEST_WRONG_PASSWORDS, MOST_WRONG_PASSWORDS = 3, 100
# Every address a client asks for is compared with each of them.
MOST_BLOCKED_NETWORKS = 200


def most_connections(megabytes: int) -> int:
    """How many fit in that much memory: 750 take 400 MB, and the rest 112 MB."""
    return max(1, (megabytes - 112) * MOST_CONNECTIONS // 400)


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
    """Whom clients can reach, and how much they can do."""

    # Who can connect without a login: "local" is everyone if only this machine can
    # reach the proxy and nobody otherwise, "anyone" is everyone, "never" is nobody.
    anonymous: str = "local"
    allow_private: bool = False
    block_networks: tuple[Network, ...] = ()
    udp_address: str | None = None
    connections_per_user: int = 500
    connections_in_total: int = MOST_CONNECTIONS
    wrong_passwords: int = 10  # a minute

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
                case _:
                    raise ValueError(f"“{name}” cannot be set to that.")
        settings = replace(self, **new)
        if settings.connections_per_user > settings.connections_in_total:
            raise ValueError(
                "One user cannot have more connections than all users in total."
            )
        return settings
