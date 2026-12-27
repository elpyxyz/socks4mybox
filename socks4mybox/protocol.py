"""SOCKS5 wire format: RFC 1928, plus RFC 1929 username/password login."""

import asyncio
import enum
import ipaddress
import struct
import typing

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
    """The request failed in a way the client is told about.

    ``reason`` is for the web UI, where it is not what the client is told.
    """

    def __init__(self, reply: Reply, message: str, reason: Reply | None = None) -> None:
        super().__init__(message)
        self.reply = reply
        self.reason = reason or reply


class _ExactReader(typing.Protocol):
    """A StreamReader, or the same over wrapped messages; see gssapi_login."""

    async def readexactly(self, size: int, /) -> bytes: ...


async def _read_byte(reader: _ExactReader) -> int:
    return (await reader.readexactly(1))[0]


async def _read_prefixed(reader: _ExactReader) -> bytes:
    """Read a field that starts with its own length in one byte."""
    return await reader.readexactly(await _read_byte(reader))


async def _expect_version(reader: _ExactReader, expected: int) -> None:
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


async def read_request(reader: _ExactReader) -> tuple[int, str, int]:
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


def _encode_address(host: str, port: int) -> bytes:
    # Link-local IPv6 addresses carry a "%interface" suffix the format lacks.
    address = ipaddress.ip_address(host.partition("%")[0])
    kind = AddressType.IPV4 if address.version == 4 else AddressType.IPV6
    return bytes([kind]) + address.packed + struct.pack("!H", port)


def encode_reply(reply: Reply, host: str = "0.0.0.0", port: int = 0) -> bytes:
    return bytes([VERSION, reply, 0]) + _encode_address(host, port)


def decode_datagram(data: bytes) -> tuple[str, int, bytes]:
    """Read a client's UDP datagram; return its target host, port and payload."""
    try:
        _reserved, fragment, address_type = struct.unpack_from("!HBB", data)
        if fragment:
            # Reassembly is optional, and RFC 1928 says to drop these without it.
            raise ProtocolError("fragmented datagram")
        start = 4
        if address_type == AddressType.DOMAIN:
            size = data[start]
            start += 1
        elif address_type == AddressType.IPV4:
            size = 4
        elif address_type == AddressType.IPV6:
            size = 16
        else:
            raise ProtocolError(f"unknown address type {address_type}")
        address = data[start : start + size]
        # Fails if the address before it was cut short, too.
        (port,) = struct.unpack_from("!H", data, start + size)
        if address_type == AddressType.DOMAIN:
            host = address.decode("utf-8")
        else:
            host = str(ipaddress.ip_address(address))
    except (struct.error, IndexError, UnicodeDecodeError) as error:
        raise ProtocolError(f"malformed datagram: {error}") from None
    # An empty name would otherwise resolve to the proxy's own machine.
    if not host:
        raise ProtocolError("empty host name")
    return host, port, data[start + size + 2 :]


def encode_datagram(host: str, port: int, payload: bytes) -> bytes:
    """Wrap a datagram that came from ``host`` for the client."""
    return bytes(3) + _encode_address(host, port) + payload
