"""Finding out which public addresses belong to this machine and its networks."""

import ipaddress
import socket
import struct

type Network = ipaddress.IPv4Network | ipaddress.IPv6Network

# From Linux's netlink.h, rtnetlink.h and if_addr.h.
_REQUEST_ALL = 0x1 | 0x300  # NLM_F_REQUEST | NLM_F_DUMP
_ERROR, _DONE = 2, 3
_NEW_ADDRESS, _GET_ADDRESS = 20, 22
_ADDRESS, _LOCAL = 1, 2
_HEADER = struct.Struct("=IHHII")  # length, type, flags, sequence, port
_ENTRY = struct.Struct("=BBBBI")  # family, prefix length, flags, scope, interface
_ATTRIBUTE = struct.Struct("=HH")  # length, type


def local_networks() -> list[Network] | None:
    """The networks this machine has an address in, or None if it cannot tell.

    Only Linux can. An IPv6 address counts as at least its /64, which is always one
    network, even where the machine was told about its own address only.
    """
    if not hasattr(socket, "AF_NETLINK"):
        return None
    networks: list[Network] = []
    try:
        with socket.socket(
            socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE
        ) as sock:
            # The kernel answers at once; this is only to never hang on it.
            sock.settimeout(1)
            body = _ENTRY.pack(socket.AF_UNSPEC, 0, 0, 0, 0)
            size = _HEADER.size + len(body)
            sock.sendto(_HEADER.pack(size, _GET_ADDRESS, _REQUEST_ALL, 1, 0) + body, (0, 0))
            while True:
                data = sock.recv(256 * 1024)
                while data:
                    length, kind, *_ = _HEADER.unpack_from(data)
                    if kind == _DONE:
                        return networks
                    if kind == _ERROR or length < _HEADER.size:
                        return None
                    if kind == _NEW_ADDRESS:
                        networks += _networks(data[_HEADER.size : length])
                    data = data[_aligned(length) :]
    except (OSError, struct.error):
        return None


def _networks(entry: bytes) -> list[Network]:
    family, prefix, *_ = _ENTRY.unpack_from(entry)
    if family not in (socket.AF_INET, socket.AF_INET6):
        return []
    found = []
    position = _ENTRY.size
    while position + _ATTRIBUTE.size <= len(entry):
        length, kind = _ATTRIBUTE.unpack_from(entry, position)
        if length < _ATTRIBUTE.size:
            break
        # They differ on links between two machines: _ADDRESS is the other one's.
        if kind in (_ADDRESS, _LOCAL):
            address = ipaddress.ip_address(
                entry[position + _ATTRIBUTE.size : position + length]
            )
            # Some VPNs claim the whole internet as their network.
            bits = prefix or address.max_prefixlen
            if address.version == 6:
                bits = min(bits, 64)
            found.append(ipaddress.ip_network((address, bits), strict=False))
        position += _aligned(length)
    return found


def _aligned(length: int) -> int:
    return (length + 3) & ~3


def is_own_address(host: str) -> bool:
    """Whether ``host`` is an address of this machine, on any system.

    To reach itself a machine uses the very address it wants to reach. Connecting
    a UDP socket finds that out without sending anything.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.connect((host, 9))
            return sock.getsockname()[0] == host
    except OSError:
        return False
