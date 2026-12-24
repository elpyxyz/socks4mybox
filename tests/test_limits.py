"""What keeps one client from guessing passwords, prying or crowding others out."""

import asyncio
import ipaddress
import os
import socket
import sys
import time
import unittest
from unittest import mock

from socks4mybox.limits import LoginThrottle, Throttle, allowance, network
from socks4mybox.local import is_own_address, local_networks
from socks4mybox.resolver import is_public
from socks4mybox.server import _open_first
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
            "fec0::1",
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


    async def test_a_strong_password_works_while_others_guess(self):
        strong = "Vr3xkQ9ztLm2yBw8nHc5"
        proxy = await self.start_proxy(users=USERS | {"carol": strong})
        for name in ("alice", "carol"):
            for number in range(15):
                await self.log_in(proxy, name, f"guess{number}")
        self.assertTrue((await self.log_in(proxy, "carol", strong))[1])
        self.assertFalse((await self.log_in(proxy, "carol", strong[::-1]))[1])
        self.assertFalse((await self.log_in(proxy, "alice", "s3cret"))[1])

    def test_which_passwords_may_be_tried_more_often(self):
        for password in (b"", b"s3cret", b"a" * 40, b"password" * 3, b"Vr3xkQ9ztLm2yBw"):
            self.assertEqual(allowance(password), 1, password)
        self.assertEqual(allowance(b"Vr3xkQ9ztLm2yBw8nHc5"), 10)

    def test_long_passwords_can_be_tried_more_often_but_not_endlessly(self):
        throttle = LoginThrottle()
        with mock.patch("time.monotonic", return_value=1000) as clock:
            for number in range(150):
                guess = b"Password12345678-%d" % number
                self.assertEqual(
                    throttle.refuses("192.0.2.1", b"alice", guess), number >= 100
                )
                throttle.failed("192.0.2.1", b"alice", guess)
            # They do not use up the tries for short ones, or for other users.
            self.assertFalse(throttle.refuses("192.0.2.1", b"alice", b"short"))
            self.assertFalse(throttle.refuses("192.0.2.1", b"bob", guess))
            clock.return_value = 1061
            self.assertFalse(throttle.refuses("192.0.2.1", b"alice", guess))

    async def test_long_guesses_stop_at_the_proxy(self):
        password = "Password12345678"
        proxy = await self.start_proxy(users={"alice": password})
        for number in range(100):
            await self.log_in(proxy, "alice", f"{password}-{number}")
        self.assertFalse((await self.log_in(proxy, "alice", password))[1])
        self.assertEqual(proxy.events[-1].detail, "too many wrong logins")

    def test_a_large_ipv6_network_cannot_guess_from_each_of_its_parts(self):
        for prefix, allowed in (
            ("2001:db8:0:{:x}::1", 40),
            ("2001:db8:0:{:x}00::1", 160),
        ):
            throttle = LoginThrottle()
            guesses = 0
            for number in range(256):
                client = prefix.format(number)
                for _ in range(10):
                    if not throttle.refuses(client, b"alice", b"guess"):
                        guesses += 1
                        throttle.failed(client, b"alice", b"guess")
            self.assertEqual(guesses, allowed)
            self.assertFalse(throttle.refuses("2001:db8:1::1", b"alice", b"guess"))
            self.assertFalse(throttle.refuses(client, b"bob", b"guess"))


class ShareTests(LimitTestCase):
    async def assert_newest_wins(self):
        proxy = await self.start_proxy()
        waiting = [await self.dial(proxy) for _ in range(3)]
        await asyncio.sleep(0.05)
        with self.assertLogs("socks4mybox.server", "WARNING") as logs:
            for _ in range(2):
                stream = await self.dial(proxy)
                hello = await self.exchange(stream, b"\x05\x01\x00", 2)
                self.assertEqual(hello, b"\x05\x00")
        self.assertEqual(len(logs.output), 1)
        for oldest in waiting[:2]:
            await self.assert_closed(oldest)
        # The third one still has its place.
        hello = await self.exchange(waiting[2], b"\x05\x01\x00", 2)
        self.assertEqual(hello, b"\x05\x00")

    async def test_silent_clients_of_one_address_do_not_keep_others_out(self):
        with mock.patch("socks4mybox.server.HANDSHAKES_PER_CLIENT", 3):
            await self.assert_newest_wins()

    async def test_clients_that_have_not_logged_in_are_limited_in_total(self):
        with mock.patch("socks4mybox.server.HANDSHAKES_IN_TOTAL", 3):
            await self.assert_newest_wins()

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


class NamesTestCase(UdpTestCase):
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


class PrivateNetworkTests(NamesTestCase):
    async def test_blocked_by_address_and_by_name(self):
        port = await self.start_echo()
        proxy = await self.start_proxy(allow_private=False)
        with self.names(rebind=["127.0.0.1"]):
            for request in (
                ipv4_request(port),
                ipv4_request(port, "0.0.0.0"),
                domain_request(port, b"127.0.0.1"),
            ):
                with self.subTest(request=request):
                    _, code = await self.connect(proxy, request)
                    self.assertEqual(code, 2)

            # Names get the answer for one that does not exist: which names a
            # private network has is not for clients to know, only for the log.
            for name in (b"localhost", b"127.1", b"rebind"):
                with self.subTest(name=name):
                    _, code = await self.connect(proxy, domain_request(port, name))
                    self.assertEqual(code, 4)
                    self.assertEqual(proxy.events[-1].detail, "not allowed")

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


def networks(*texts):
    return [ipaddress.ip_network(text) for text in texts]


class OwnNetworkTests(NamesTestCase):
    """Public addresses that lead to this machine or its neighbours."""

    async def codes(self, proxy, *hosts):
        """The reply codes for ``hosts``; connecting to them is always refused."""

        async def open_connection(host, port, **options):
            raise ConnectionRefusedError(111, "refused")

        codes = []
        for host in hosts:
            stream = await self.dial(proxy)
            await self.exchange(stream, b"\x05\x01\x00", 2)
            request = domain_request(80, host.encode())
            with mock.patch("asyncio.open_connection", open_connection):
                codes.append((await self.exchange(stream, request, 10))[1])
        return codes

    async def test_networks_of_this_machine_are_blocked(self):
        found = networks("9.9.9.0/28", "2606:4700:1:2::/64")
        with mock.patch("socks4mybox.resolver.local_networks", return_value=found):
            proxy = await self.start_proxy(allow_private=False)
            with self.names(mine=["9.9.9.9"]):
                codes = await self.codes(
                    proxy,
                    "9.9.9.9",
                    "9.9.9.1",
                    "mine",
                    "2606:4700:1:2::5",
                    "64:ff9b::909:909",
                    "::ffff:9.9.9.9",
                    "9.9.9.16",
                    "2606:4700:1:3::5",
                )
        self.assertEqual(codes, [2, 2, 4, 2, 2, 2, 5, 5])

    async def test_an_address_that_appears_later_is_noticed(self):
        with (
            mock.patch("socks4mybox.resolver.local_networks", return_value=[]) as found,
            mock.patch("socks4mybox.resolver.NETWORKS_LIFETIME", 0),
        ):
            proxy = await self.start_proxy(allow_private=False)
            before = await self.codes(proxy, "9.9.9.9")
            found.return_value = networks("9.9.9.9/32")
            self.assertEqual((before, await self.codes(proxy, "9.9.9.9")), ([5], [2]))

    async def test_named_networks_are_blocked_even_if_private_ones_are_allowed(self):
        for allow_private in (False, True):
            proxy = await self.start_proxy(
                allow_private=allow_private, block_networks=networks("9.9.9.0/24")
            )
            codes = await self.codes(proxy, "9.9.9.9", "9.9.8.9")
            self.assertEqual(codes, [2, 5])

    async def test_the_address_clients_send_udp_to_is_blocked(self):
        proxy = await self.start_proxy(allow_private=False, udp_address="9.9.9.9")
        self.assertEqual(await self.codes(proxy, "9.9.9.9", "9.9.9.8"), [2, 5])
        await self.start_proxy(allow_private=False, udp_address="fe80::1%eth0")

    @unittest.skipUnless(sys.platform == "linux", "asks the Linux kernel")
    def test_networks_are_read_from_the_system(self):
        self.assertIn(ipaddress.ip_network("127.0.0.0/8"), local_networks())

    def test_own_address_is_recognized_without_a_list(self):
        self.assertTrue(is_own_address("127.0.0.1"))
        self.assertFalse(is_own_address("192.0.2.1"))


class UnreadDataTests(ServerTestCase):
    """Clients and targets that stop reading."""

    async def finished_but_unread(self, proxy, size=100_000):
        """A connection whose target is done, with data left that nobody reads.

        The proxy's buffers hold the default size, so for the proxy, too, the
        target is done.
        """

        async def send(reader, writer):
            writer.write(bytes(size))
            await writer.drain()

        port = await self.start_target(send)
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        sock.setblocking(False)
        self.addCleanup(sock.close)
        loop = asyncio.get_running_loop()
        await loop.sock_connect(sock, proxy.addresses[0][:2])
        await loop.sock_sendall(sock, b"\x05\x01\x00")
        await loop.sock_recv(sock, 2)
        await loop.sock_sendall(sock, ipv4_request(port))
        self.assertEqual((await loop.sock_recv(sock, 10))[1], 0)
        sock.shutdown(socket.SHUT_WR)
        await asyncio.sleep(0.3)
        return sock

    async def test_counts_as_open_until_everything_is_read(self):
        port = await self.start_echo()
        for size in (100_000, 1_000_000):
            with (
                self.subTest(size=size),
                mock.patch("socks4mybox.server.CONNECTIONS_PER_USER", 1),
            ):
                proxy = await self.start_proxy()
                sock = await self.finished_but_unread(proxy, size)
                self.assertEqual(len(proxy.connections), 1)
                self.assertEqual((await self.connect(proxy, ipv4_request(port)))[1], 1)

                received = 0
                async with asyncio.timeout(10):
                    while data := await asyncio.get_running_loop().sock_recv(sock, 65536):
                        received += len(data)
                    while proxy.connections:
                        await asyncio.sleep(0.02)
                self.assertEqual(received, size)
                self.assertEqual((await self.connect(proxy, ipv4_request(port)))[1], 0)

    async def test_ends_if_nothing_is_read_for_long(self):
        with mock.patch("socks4mybox.server.STALLED_AFTER", 0.5):
            proxy = await self.start_proxy()
            sock = await self.finished_but_unread(proxy)
            self.assertEqual(len(proxy.connections), 1)
            async with asyncio.timeout(5):
                while proxy.connections:
                    await asyncio.sleep(0.02)
            # Not merely forgotten: the system does not hold on to the data either.
            with self.assertRaises(ConnectionResetError):
                async with asyncio.timeout(5):
                    while await asyncio.get_running_loop().sock_recv(sock, 65536):
                        pass

    async def test_can_be_ended_by_hand(self):
        proxy = await self.start_proxy()
        await self.finished_but_unread(proxy)
        [number] = proxy.connections
        self.assertTrue(proxy.disconnect(number))
        await asyncio.sleep(0.05)
        self.assertFalse(proxy.connections)

    @unittest.skipUnless(sys.platform == "linux", "a Linux setting")
    async def test_the_system_does_not_take_megabytes_for_a_side_that_stalls(self):
        async def never_read(reader, writer):
            reader._transport.pause_reading()
            await asyncio.sleep(60)

        port = await self.start_target(never_read)
        proxy = await self.start_proxy()
        (_, writer), _ = await self.connect(proxy, ipv4_request(port))
        with self.assertRaises(TimeoutError):
            async with asyncio.timeout(1):
                while True:
                    writer.write(bytes(65536))
                    await writer.drain()
        # This much has gone into the buffers towards the target.
        [connection] = proxy.connections.values()
        self.assertLess(connection.sent, 2_000_000)

    @unittest.skipUnless(sys.platform == "linux", "reads /proc")
    async def test_memory_of_stalled_connections(self):
        count = 100
        port = await self.start_target(self.send_forever)
        with socket.create_server(("127.0.0.1", 0)) as free:
            proxy_port = free.getsockname()[1]
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            *("-m", "socks4mybox", "--private-network", "allow"),
            *("--port", str(proxy_port)),
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(20):
                await process.stderr.readline()  # it is listening
                before = self.memory(process.pid)
                for _ in range(count):
                    reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
                    self.addCleanup(writer.transport.abort)
                    writer.write(b"\x05\x01\x00")
                    await reader.readexactly(2)
                    writer.write(ipv4_request(port))
                    self.assertEqual((await reader.readexactly(10))[1], 0)
                    writer.transport.pause_reading()
                    sending = asyncio.create_task(self.send_forever(reader, writer))
                    self.addCleanup(sending.cancel)
                await asyncio.sleep(1.5)
                used = self.memory(process.pid) - before
        finally:
            process.kill()
            await process.communicate()
        self.assertLess(used / count, 300_000)

    async def send_forever(self, reader, writer):
        while True:
            writer.write(bytes(65536))
            await writer.drain()

    def memory(self, pid):
        with open(f"/proc/{pid}/statm") as file:
            return int(file.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")


class TotalTests(ServerTestCase):
    async def test_connections_of_all_users_together_are_limited(self):
        port = await self.start_echo()
        with mock.patch("socks4mybox.server.CONNECTIONS_IN_TOTAL", 2):
            proxy = await self.start_proxy(users=USERS)
            codes = []
            for name in (b"alice", b"bob", b"bob"):
                stream = await self.dial(proxy)
                await self.exchange(stream, PASSWORD_HELLO, 2)
                await self.exchange(stream, login(name, b"s3cret"), 2)
                codes.append((await self.exchange(stream, ipv4_request(port), 10))[1])
        self.assertEqual(codes, [0, 0, 1])


class FallbackTests(ServerTestCase):
    async def test_a_name_with_many_addresses_opens_few_sockets(self):
        tried, trying, most = [], 0, 0

        async def open_connection(host, port, **options):
            nonlocal trying, most
            tried.append(host)
            trying += 1
            most = max(most, trying)
            try:
                await asyncio.sleep(0.05)
                raise OSError("no answer")
            finally:
                trying -= 1

        addresses = [(socket.AF_INET, f"8.8.8.{number}") for number in range(40)]
        with (
            mock.patch("asyncio.open_connection", open_connection),
            mock.patch("socks4mybox.server.HAPPY_EYEBALLS_DELAY", 0.001),
            self.assertRaises(OSError),
        ):
            await _open_first(addresses, 80)
        self.assertEqual((len(tried), most), (8, 3))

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
