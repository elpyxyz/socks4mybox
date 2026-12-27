"""The box's way to the control center through WireGuard, once it has joined.

A box joins any way it can. Then it asks the control center for a place in its WireGuard
network, tries that, and from then on never goes around it. Changing a network takes rights
that the proxy must not have, so a container of its own does that; see tunnel.py. The two
share a folder:

    public.key    the box's public key in that network; the private one stays over there
    way.json      where the proxy wants to go, see ``Way``
    center.sock   what is sent here comes out at the control center
"""

import asyncio
import base64
import dataclasses
import ipaddress
import json
import os
import ssl
import tempfile
from pathlib import Path

from . import center
from .identity import Identity
from .records import format_address
from .settings import parse_host, parse_port

PUBLIC_KEY = "public.key"
WAY = "way.json"
SOCKET = "center.sock"


@dataclasses.dataclass(frozen=True)
class Way:
    """This box's place in the network, and the control center's."""

    address: str
    center_address: str
    center_port: int
    center_key: str
    center_endpoint: str  # where the internet finds it, such as control.example.com:51820

    @classmethod
    def parse(cls, data: object) -> "Way":
        """Raises ValueError unless it is all there and is what it should be.

        Root gives it to commands, and nothing but the control center may be at its end.
        """
        match data:
            case {
                "address": str(address),
                "center_address": str(center_address),
                "center_port": int(center_port),
                "center_key": str(center_key),
                "center_endpoint": str(center_endpoint),
            }:
                host, _, port = center_endpoint.rpartition(":")
                if not (host := parse_host(host)):
                    raise ValueError("the WireGuard server has no address")
                return cls(
                    _private_address(address),
                    _private_address(center_address),
                    parse_port(str(center_port)),
                    check_key(center_key),
                    format_address((host, parse_port(port))),
                )
        raise ValueError("the way through WireGuard is not complete")


def _private_address(text: str) -> str:
    address = ipaddress.IPv4Address(text)
    if not address.is_private or address.is_loopback or address.is_unspecified:
        raise ValueError(f"{address} cannot be in a WireGuard network")
    return str(address)


def check_key(text: str) -> str:
    """Return the public key without spaces around it, or raise ValueError."""
    key = text.strip()
    if len(key) != 44 or len(base64.b64decode(key, validate=True)) != 32:
        raise ValueError("that is not a WireGuard key")
    return key


class WireGuard:
    """The proxy's side of the shared folder."""

    def __init__(self, folder: str | os.PathLike) -> None:
        self._folder = Path(folder)

    def public_key(self) -> str:
        """This box's, or "" as long as the other container has not started."""
        try:
            return check_key((self._folder / PUBLIC_KEY).read_text())
        except FileNotFoundError:
            return ""

    def way_of(self, identity: Identity) -> Way | None:
        """The only way this box still takes, or None if it has not moved there yet."""
        try:
            return Way.parse(json.loads(_kept(identity).read_text()))
        except FileNotFoundError:
            return None

    def keep(self, identity: Identity, way: Way) -> None:
        """There is no going back from here, but with a new join code."""
        replace_file(_kept(identity), json.dumps(dataclasses.asdict(way)), 0o600)

    async def ask(
        self, way: Way, tls: ssl.SSLContext, method: str, path: str, data: dict | None = None
    ) -> bytes:
        """As ``center.ask``. The other container only passes on what is encrypted."""
        wanted = json.dumps(dataclasses.asdict(way))
        file = self._folder / WAY
        if not file.exists() or file.read_text() != wanted:
            await asyncio.to_thread(replace_file, file, wanted)
        address = (way.center_address, way.center_port)
        return await center.ask(
            address, tls, method, path, data, through=str(self._folder / SOCKET)
        )


def _kept(identity: Identity) -> Path:
    # With the certificate, so that a new join code starts anew.
    return identity.folder / "wireguard.json"


def replace_file(path: Path, text: str, mode: int = 0o644) -> None:
    """In one step, so that nobody reads half of it. By default, the other container may
    read it, which runs as another user."""
    number, new = tempfile.mkstemp(prefix=f"{path.name}.", dir=path.parent)
    try:
        with open(number, "w") as file:
            file.write(text)
            os.fchmod(number, mode)
            file.flush()
            os.fsync(number)
        os.replace(new, path)
    except BaseException:
        os.unlink(new)
        raise
