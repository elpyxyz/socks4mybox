"""End-to-end tests: raw SOCKS5 bytes over real loopback sockets."""

import asyncio
import contextlib
import dataclasses
import socket
import struct
import time
import unittest
from unittest import mock

from socks4mybox.server import Socks5Server
from socks4mybox.settings import Settings

NO_AUTH_HELLO = b"\x05\x01\x00"
PASSWORD_HELLO = b"\x05\x01\x02"


def ipv4_request(port, host="127.0.0.1", command=1):
    return bytes([5, command, 0, 1]) + socket.inet_aton(host) + struct.pack("!H", port)


def domain_request(port, name):
    return bytes([5, 1, 0, 3, len(name)]) + name + struct.pack("!H", port)


def login(username, password):
    return bytes([1, len(username)]) + username + bytes([len(password)]) + password


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ServerTestCase(unittest.IsolatedAsyncioTestCase):
    async def start_proxy(self, **options):
        # The targets of most tests are on this machine.
        settings = {"allow_private": True}
        for field in dataclasses.fields(Settings):
            if field.name in options:
                settings[field.name] = options.pop(field.name)
        proxy = Socks5Server("127.0.0.1", 0, settings=Settings(**settings), **options)
        await proxy.start()
        self.addAsyncCleanup(proxy.close)
        return proxy

    async def start_target(self, handler, host="127.0.0.1"):
        async def run(reader, writer):
            with contextlib.suppress(ConnectionError):
                await handler(reader, writer)
            writer.close()

        server = await asyncio.start_server(run, host, 0)
        self.addCleanup(server.close)
        return server.sockets[0].getsockname()[1]

    async def start_echo(self, host="127.0.0.1"):
        async def echo(reader, writer):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()

        return await self.start_target(echo, host)

    async def dial(self, proxy):
        reader, writer = await asyncio.open_connection(*proxy.addresses[0][:2])
        self.addCleanup(writer.close)
        return reader, writer

    async def exchange(self, stream, data, size):
        reader, writer = stream
        writer.write(data)
        async with asyncio.timeout(5):
            return await reader.readexactly(size)

    async def socks_login(self, proxy, name, password):
        """Return the stream and whether the login was accepted."""
        stream = await self.dial(proxy)
        await self.exchange(stream, PASSWORD_HELLO, 2)
        answer = await self.exchange(stream, login(name.encode(), password.encode()), 2)
        return stream, answer[1] == 0

    async def assert_closed(self, stream):
        async with asyncio.timeout(5):
            with contextlib.suppress(ConnectionResetError):
                self.assertEqual(await stream[0].read(), b"")

    async def connect(self, proxy, request):
        """Negotiate without authentication; return the stream and reply code."""
        stream = await self.dial(proxy)
        self.assertEqual(await self.exchange(stream, NO_AUTH_HELLO, 2), b"\x05\x00")
        reply = await self.exchange(stream, request, 10)
        self.assertEqual((reply[0], reply[2]), (5, 0))
        return stream, reply[1]


class ConnectTests(ServerTestCase):
    async def test_ipv4(self):
        port = await self.start_echo()
        stream, code = await self.connect(await self.start_proxy(), ipv4_request(port))
        self.assertEqual(code, 0)
        self.assertEqual(await self.exchange(stream, b"hello", 5), b"hello")

    async def test_domain_is_resolved_by_the_proxy(self):
        port = await self.start_echo()
        stream, code = await self.connect(
            await self.start_proxy(), domain_request(port, b"localhost")
        )
        self.assertEqual(code, 0)
        self.assertEqual(await self.exchange(stream, b"hello", 5), b"hello")

    async def test_ipv6(self):
        try:
            port = await self.start_echo("::1")
        except OSError:
            self.skipTest("no IPv6 loopback here")
        stream = await self.dial(await self.start_proxy())
        await self.exchange(stream, NO_AUTH_HELLO, 2)
        address = socket.inet_pton(socket.AF_INET6, "::1")
        request = b"\x05\x01\x00\x04" + address + struct.pack("!H", port)
        reply = await self.exchange(stream, request, 22)
        self.assertEqual(reply[:20], b"\x05\x00\x00\x04" + address)
        self.assertEqual(await self.exchange(stream, b"hello", 5), b"hello")

    async def test_handshake_split_into_single_bytes(self):
        port = await self.start_echo()
        reader, writer = await self.dial(await self.start_proxy())
        for byte in NO_AUTH_HELLO + ipv4_request(port) + b"hi":
            writer.write(bytes([byte]))
            await writer.drain()
            await asyncio.sleep(0.001)
        async with asyncio.timeout(5):
            answer = await reader.readexactly(2 + 10 + 2)
        self.assertEqual(answer[:4], b"\x05\x00\x05\x00")
        self.assertEqual(answer[-2:], b"hi")

    async def test_large_transfer_arrives_intact(self):
        port = await self.start_echo()
        (reader, writer), _ = await self.connect(
            await self.start_proxy(), ipv4_request(port)
        )
        payload = bytes(range(256)) * 20_000

        async def send():
            writer.write(payload)
            await writer.drain()
            writer.write_eof()

        async with asyncio.timeout(20):
            _, received = await asyncio.gather(send(), reader.read())
        self.assertEqual(received, payload)

    async def test_half_close_still_delivers_the_answer(self):
        async def answer_after_eof(reader, writer):
            request = await reader.read()
            writer.write(b"got " + request)
            await writer.drain()

        port = await self.start_target(answer_after_eof)
        (reader, writer), _ = await self.connect(
            await self.start_proxy(), ipv4_request(port)
        )
        writer.write(b"all")
        writer.write_eof()
        async with asyncio.timeout(5):
            self.assertEqual(await reader.read(), b"got all")

    async def test_many_clients_at_once(self):
        port = await self.start_echo()
        proxy = await self.start_proxy()

        async def client(number):
            stream, _ = await self.connect(proxy, ipv4_request(port))
            message = b"%04d" % number
            self.assertEqual(await self.exchange(stream, message, 4), message)

        await asyncio.gather(*(client(number) for number in range(100)))


class FailureTests(ServerTestCase):
    async def assert_refused(self, request, expected, **options):
        stream, code = await self.connect(await self.start_proxy(**options), request)
        self.assertEqual(code, expected)
        await self.assert_closed(stream)

    async def test_connection_refused(self):
        await self.assert_refused(ipv4_request(free_port()), 5)

    async def test_unresolvable_name(self):
        error = socket.gaierror(socket.EAI_NONAME, "unknown")
        real = socket.getaddrinfo

        def fake(host, *args, **options):
            if host == "nowhere.invalid":
                raise error
            return real(host, *args, **options)

        with mock.patch("socket.getaddrinfo", fake):
            await self.assert_refused(domain_request(80, b"nowhere.invalid"), 4)

    async def test_connect_timeout(self):
        real = socket.getaddrinfo

        def fake(host, *args, **options):
            if host == "slow.invalid":
                time.sleep(0.3)
            return real(host, *args, **options)

        with mock.patch("socket.getaddrinfo", fake):
            await self.assert_refused(
                domain_request(80, b"slow.invalid"), 4, connect_timeout=0.05
            )

    async def test_malformed_names(self):
        for name in (b"", b"a\x00b", b"\xff\xfe", b"a" * 200, b"a..b"):
            with self.subTest(name=name):
                await self.assert_refused(domain_request(80, name), 1)

    async def test_bind_and_unknown_commands_are_not_supported(self):
        for command in (2, 9):
            with self.subTest(command=command):
                await self.assert_refused(ipv4_request(80, command=command), 7)

    async def test_unknown_address_type(self):
        await self.assert_refused(b"\x05\x01\x00\x02", 8)

    async def test_other_protocol_versions_are_dropped(self):
        for hello in (b"\x04\x01\x00\x50\x7f\x00\x00\x01\x00", b"GET / HTTP/1.1\r\n\r\n"):
            with self.subTest(hello=hello):
                stream = await self.dial(await self.start_proxy())
                stream[1].write(hello)
                await self.assert_closed(stream)

    async def test_silent_client_is_dropped(self):
        stream = await self.dial(await self.start_proxy(handshake_timeout=0.05))
        await self.assert_closed(stream)

    async def test_close_ends_open_connections(self):
        port = await self.start_echo()
        proxy = await self.start_proxy()
        stream, _ = await self.connect(proxy, ipv4_request(port))
        async with asyncio.timeout(5):
            await proxy.close()
        await self.assert_closed(stream)


class AuthenticationTests(ServerTestCase):
    users = {"alice": "s3cret", "žofie": "heslo:ž"}

    async def test_correct_password(self):
        port = await self.start_echo()
        proxy = await self.start_proxy(users=self.users)
        for username, password in self.users.items():
            with self.subTest(username=username):
                stream = await self.dial(proxy)
                self.assertEqual(
                    await self.exchange(stream, PASSWORD_HELLO, 2), b"\x05\x02"
                )
                credentials = login(username.encode(), password.encode())
                self.assertEqual(
                    await self.exchange(stream, credentials, 2), b"\x01\x00"
                )
                reply = await self.exchange(stream, ipv4_request(port), 10)
                self.assertEqual(reply[1], 0)

    async def test_wrong_credentials(self):
        proxy = await self.start_proxy(users=self.users)
        for credentials in (
            login(b"alice", b"wrong"),
            login(b"bob", b"s3cret"),
            login(b"alice", b""),
            login(b"", b""),
            login(b"\xff", b"\xff"),
        ):
            with self.subTest(credentials=credentials):
                stream = await self.dial(proxy)
                await self.exchange(stream, PASSWORD_HELLO, 2)
                self.assertEqual(
                    await self.exchange(stream, credentials, 2), b"\x01\x01"
                )
                await self.assert_closed(stream)

    async def test_client_without_password_support_is_rejected(self):
        stream = await self.dial(await self.start_proxy(users=self.users))
        self.assertEqual(await self.exchange(stream, NO_AUTH_HELLO, 2), b"\x05\xff")
        await self.assert_closed(stream)

    async def test_empty_user_list_rejects_everyone(self):
        stream = await self.dial(await self.start_proxy(users={}))
        self.assertEqual(await self.exchange(stream, NO_AUTH_HELLO, 2), b"\x05\xff")


if __name__ == "__main__":
    unittest.main()
