"""SOCKS5 wire format: RFC 1928, plus RFC 1929 username/password login."""

import asyncio
import enum
import ipaddress
import struct

VERSION = 5
LOGIN_VERSION = 1


class Method(enum.IntEnum):
    NO_AUTH = 0x00
    GSSAPI = 0x01
    PASSWORD = 0x02
    NONE_ACCEPTABLE = 0xFF


class Command(enum.IntEnum):
    CONNECT = 1
    BIND = 2
    UDP_ASSOCIATE = 3


class AddressType(enum.IntEnum):
    IPV4 = 1
    DOMAIN = 3
    IPV6 = 4


class Reply(enum.IntEnum):
    SUCCEEDED = 0
    GENERAL_FAILURE = 1
    NOT_ALLOWED = 2
    NETWORK_UNREACHABLE = 3
    HOST_UNREACHABLE = 4
    CONNECTION_REFUSED = 5
    TTL_EXPIRED = 6
    COMMAND_NOT_SUPPORTED = 7
    ADDRESS_TYPE_NOT_SUPPORTED = 8


class ProtocolError(Exception):
    """The client does not speak the protocol, so no answer is possible."""


class RequestError(Exception):
    """The request failed in a way the client is told about."""

    def __init__(self, reply: Reply, message: str) -> None:
        super().__init__(message)
        self.reply = reply


async def _read_byte(reader: asyncio.StreamReader) -> int:
    return (await reader.readexactly(1))[0]


async def _read_prefixed(reader: asyncio.StreamReader) -> bytes:
    """Read a field that starts with its own length in one byte."""
    return await reader.readexactly(await _read_byte(reader))


async def _expect_version(reader: asyncio.StreamReader, expected: int) -> None:
    version = await _read_byte(reader)
    if version != expected:
        raise ProtocolError(f"expected version {expected}, got {version}")


async def read_methods(reader: asyncio.StreamReader) -> bytes:
    """Read the greeting; return the authentication methods on offer."""
    await _expect_version(reader, VERSION)
    return await _read_prefixed(reader)


async def read_login(reader: asyncio.StreamReader) -> tuple[bytes, bytes]:
    await _expect_version(reader, LOGIN_VERSION)
    return await _read_prefixed(reader), await _read_prefixed(reader)


async def read_request(reader: asyncio.StreamReader) -> tuple[int, str, int]:
    """Read a request; return its command, host and port."""
    await _expect_version(reader, VERSION)
    command, _reserved, address_type = await reader.readexactly(3)

    if address_type == AddressType.IPV4:
        host = str(ipaddress.IPv4Address(await reader.readexactly(4)))
    elif address_type == AddressType.IPV6:
        host = str(ipaddress.IPv6Address(await reader.readexactly(16)))
    elif address_type == AddressType.DOMAIN:
        name = await _read_prefixed(reader)
        try:
            host = name.decode("utf-8")
        except UnicodeDecodeError:
            raise RequestError(Reply.GENERAL_FAILURE, "undecodable host name") from None
        # An empty name would otherwise resolve to the proxy's own machine.
        if not host:
            raise RequestError(Reply.GENERAL_FAILURE, "empty host name")
    else:
        raise RequestError(
            Reply.ADDRESS_TYPE_NOT_SUPPORTED, f"unknown address type {address_type}"
        )

    (port,) = struct.unpack("!H", await reader.readexactly(2))
    return command, host, port


def encode_reply(reply: Reply, host: str = "0.0.0.0", port: int = 0) -> bytes:
    # Link-local IPv6 addresses carry a "%interface" suffix the format lacks.
    address = ipaddress.ip_address(host.partition("%")[0])
    kind = AddressType.IPV4 if address.version == 4 else AddressType.IPV6
    return (
        bytes([VERSION, reply, 0, kind]) + address.packed + struct.pack("!H", port)
    )
