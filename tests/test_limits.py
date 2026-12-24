"""What keeps one client from guessing passwords, prying or crowding others out."""

import asyncio
import socket
import time
import unittest
from unittest import mock

from socks4mybox.limits import Throttle, network
from socks4mybox.resolver import is_public
from tests.test_server import (
    PASSWORD_HELLO,
    ServerTestCase,
    domain_request,
    ipv4_request,
    login,
)
from tests.test_udp import ASSOCIATE, UdpTestCase, datagram

USERS = {"alice": "s3cret", "bob": "s3cret"}


class ThrottleTests(unittest.TestCase):
    def test_blocks_after_too_many_failures_and_forgives_with_time(self):
        throttle = Throttle(failures=2, seconds=60)
        with mock.patch("time.monotonic", return_value=1000) as clock:
            throttle.failed("a")
            self.assertFalse(throttle.blocked("a"))
            throttle.failed("a")
            self.assertTrue(throttle.blocked("a"))
            self.assertFalse(throttle.blocked("b"))
            clock.return_value = 1061
            self.assertFalse(throttle.blocked("a"))

    def test_old_failures_are_forgotten(self):
        throttle = Throttle(failures=2, seconds=60)
        with mock.patch("time.monotonic", return_value=1000) as clock:
            for number in range(5000):
                throttle.failed(number)
            clock.return_value = 1061
            throttle.failed("last")
        self.assertEqual(len(throttle), 1)

    def test_an_ipv6_network_counts_as_one_client(self):
        self.assertEqual(network("2001:db8::1"), network("2001:db8::ffff:2"))
        self.assertNotEqual(network("2001:db8::1"), network("2001:db8:0:1::1"))
        self.assertNotEqual(network("192.0.2.1"), network("192.0.2.2"))
        self.assertEqual(network("fe80::1%eth0"), network("fe80::2%eth0"))


class PublicAddressTests(unittest.TestCase):
    def test_public(self):
        for address in ("8.8.8.8", "2606:4700:4700::1111", "64:ff9b::808:808"):
            with self.subTest(address=address):
                self.assertTrue(is_public(address))

    def test_not_public(self):
        for address in (
            "127.0.0.1",
            "0.0.0.0",
            "10.1.2.3",
            "172.17.0.1",
            "192.168.1.1",
            "169.254.169.254",
            "100.64.0.1",
            "224.0.0.1",
            "255.255.255.255",
            "::",
            "::1",
            "fe80::1",
            "fe80::1%eth0",
            "fd00::1",
            "ff02::1",
            "::ffff:127.0.0.1",
            "::127.0.0.1",
            "64:ff9b::7f00:1",
            "2002:7f00:1::",
        ):
            with self.subTest(address=address):
                self.assertFalse(is_public(address))


class LimitTestCase(ServerTestCase):
    async def log_in(self, proxy, name, password):
        stream = await self.dial(proxy)
        await self.exchange(stream, PASSWORD_HELLO, 2)
        answer = await self.exchange(stream, login(name.encode(), password.encode()), 2)
        return stream, answer[1] == 0


class LoginLimitTests(LimitTestCase):
    async def test_guessing_stops_even_the_right_password(self):
        proxy = await self.start_proxy(users=USERS)
        for number in range(10):
            self.assertFalse((await self.log_in(proxy, "alice", f"guess{number}"))[1])
        self.assertFalse((await self.log_in(proxy, "alice", "s3cret"))[1])
        self.assertEqual(proxy.events[-1].detail, "too many wrong logins")
        # Someone else behind the same address is not affected.
        self.assertTrue((await self.log_in(proxy, "bob", "s3cret"))[1])

    async def test_new_password_lifts_the_block(self):
        proxy = await self.start_proxy(users=USERS)
        for _ in range(10):
            await self.log_in(proxy, "alice", "guess")
        proxy.set_user("alice", "new")
        self.assertTrue((await self.log_in(proxy, "alice", "new"))[1])


class ShareTests(LimitTestCase):
    async def test_silent_clients_from_one_address_are_limited(self):
        with mock.patch("socks4mybox.server.HANDSHAKES_PER_CLIENT", 3):
            proxy = await self.start_proxy()
            waiting = [await self.dial(proxy) for _ in range(3)]
            await self.assert_closed(await self.dial(proxy))
            waiting[0][1].close()
            await asyncio.sleep(0.05)
            stream = await self.dial(proxy)
            self.assertEqual(await self.exchange(stream, b"\x05\x01\x00", 2), b"\x05\x00")

    async def test_connections_per_user_are_limited(self):
        port = await self.start_echo()
        with mock.patch("socks4mybox.server.CONNECTIONS_PER_USER", 2):
            proxy = await self.start_proxy(users=USERS)
            codes = {}
            for name in ("alice", "bob"):
                codes[name] = []
                for _ in range(3):
                    stream, _ = await self.log_in(proxy, name, "s3cret")
                    reply = await self.exchange(stream, ipv4_request(port), 10)
                    codes[name].append(reply[1])
        self.assertEqual(codes, {"alice": [0, 0, 1], "bob": [0, 0, 1]})

    async def test_no_user_can_take_more_than_half_of_the_udp_ports(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            first = min(sock.getsockname()[1], 65000)
        proxy = await self.start_proxy(users=USERS, udp_ports=range(first, first + 6))
        codes = {}
        for name in ("alice", "bob"):
            codes[name] = []
            for _ in range(3):
                stream, _ = await self.log_in(proxy, name, "s3cret")
                codes[name].append((await self.exchange(stream, ASSOCIATE, 10))[1])
            stream, _ = await self.log_in(proxy, name, "s3cret")
            if name == "alice":
                self.assertEqual((await self.exchange(stream, ASSOCIATE, 10))[1], 1)
        self.assertEqual(codes["alice"], [0, 0, 0])
        self.assertEqual(codes["bob"][0], 0)

    async def test_slow_lookups_of_one_user_do_not_hold_up_another(self):
        port = await self.start_echo()
        proxy = await self.start_proxy(users=USERS)
        real = socket.getaddrinfo

        def fake(host, *args, **options):
            if host == "slow.example":
                time.sleep(1)
            return real("127.0.0.1" if str(host).endswith(".example") else host, *args, **options)

        with mock.patch("socket.getaddrinfo", fake):
            for _ in range(100):
                stream, _ = await self.log_in(proxy, "alice", "s3cret")
                stream[1].write(domain_request(port, b"slow.example"))
            await asyncio.sleep(0.1)
            stream, _ = await self.log_in(proxy, "bob", "s3cret")
            started = time.monotonic()
            reply = await self.exchange(stream, domain_request(port, b"fast.example"), 10)
            self.assertEqual(reply[1], 0)
            self.assertLess(time.monotonic() - started, 0.8)
            await proxy.close()


class PrivateNetworkTests(UdpTestCase):
    def names(self, **addresses):
        real = socket.getaddrinfo

        def fake(host, port, *args, **options):
            if host not in addresses:
                return real(host, port, *args, **options)
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port or 0))
                for address in addresses[host]
            ]

        return mock.patch("socket.getaddrinfo", fake)

    async def test_blocked_by_address_and_by_name(self):
        port = await self.start_echo()
        proxy = await self.start_proxy(allow_private=False)
        with self.names(rebind=["127.0.0.1"]):
            for request in (
                ipv4_request(port),
                ipv4_request(port, "0.0.0.0"),
                domain_request(port, b"localhost"),
                domain_request(port, b"127.0.0.1"),
                domain_request(port, b"127.1"),
                domain_request(port, b"rebind"),
            ):
                with self.subTest(request=request):
                    _, code = await self.connect(proxy, request)
                    self.assertEqual(code, 2)

    async def test_only_public_addresses_of_a_name_are_tried(self):
        tried = []

        async def open_connection(host, port, **options):
            tried.append(host)
            raise ConnectionRefusedError(111, "refused")

        proxy = await self.start_proxy(allow_private=False)
        stream = await self.dial(proxy)
        await self.exchange(stream, b"\x05\x01\x00", 2)
        with self.names(mixed=["10.0.0.1", "8.8.8.8"]):
            with mock.patch("asyncio.open_connection", open_connection):
                reply = await self.exchange(stream, domain_request(80, b"mixed"), 10)
        self.assertEqual((reply[1], tried), (5, ["8.8.8.8"]))

    async def test_udp(self):
        port = await self.start_udp_echo()
        _, relay = await self.associate(await self.start_proxy(allow_private=False))
        sock = self.udp_socket()
        with self.names(rebind=["127.0.0.1"]):
            for host in ("127.0.0.1", b"localhost", b"rebind"):
                await self.send(sock, datagram(host, port, b"hi"), relay)
            await self.assert_silent(sock)


class FallbackTests(ServerTestCase):
    async def test_next_address_is_tried(self):
        port = await self.start_echo()
        real = socket.getaddrinfo

        def fake(host, *args, **options):
            if host != "two.example":
                return real(host, *args, **options)
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))
                for address in ("127.0.0.9", "127.0.0.1")
            ]

        with mock.patch("socket.getaddrinfo", fake):
            _, code = await self.connect(
                await self.start_proxy(), domain_request(port, b"two.example")
            )
        self.assertEqual(code, 0)
