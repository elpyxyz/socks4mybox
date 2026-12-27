"""UDP ASSOCIATE end to end: real datagrams over loopback sockets."""

import asyncio
import contextlib
import random
import socket
import struct
import time
from unittest import mock

from tests.test_server import PASSWORD_HELLO, ServerTestCase, ipv4_request, login

ASSOCIATE = ipv4_request(0, "0.0.0.0", command=3)


def packed(host, port):
    """A SOCKS address: its type, the address itself and the port."""
    if isinstance(host, bytes):
        return bytes([3, len(host)]) + host + struct.pack("!H", port)
    kind, family = (4, socket.AF_INET6) if ":" in host else (1, socket.AF_INET)
    return bytes([kind]) + socket.inet_pton(family, host) + struct.pack("!H", port)


def datagram(host, port, payload, fragment=0):
    return bytes([0, 0, fragment]) + packed(host, port) + payload


class UdpTestCase(ServerTestCase):
    def udp_socket(self, host="127.0.0.1"):
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_DGRAM)
        self.addCleanup(sock.close)
        sock.setblocking(False)
        sock.bind((host, 0))
        return sock

    async def start_udp_echo(self, host="127.0.0.1", prefix=b""):
        sock = self.udp_socket(host)
        loop = asyncio.get_running_loop()

        async def echo():
            while True:
                data, address = await loop.sock_recvfrom(sock, 65536)
                await loop.sock_sendto(sock, prefix + data, address)

        task = asyncio.create_task(echo())
        self.addCleanup(task.cancel)
        return sock.getsockname()[1]

    async def associate(self, proxy):
        """Return the control connection and the relay's address."""
        stream, code = await self.connect_reply(proxy)
        self.assertEqual(code[1], 0)
        return stream, (socket.inet_ntoa(code[4:8]), struct.unpack("!H", code[8:])[0])

    async def connect_reply(self, proxy):
        stream = await self.dial(proxy)
        await self.exchange(stream, b"\x05\x01\x00", 2)
        return stream, await self.exchange(stream, ASSOCIATE, 10)

    async def send(self, sock, data, relay):
        await asyncio.get_running_loop().sock_sendto(sock, data, relay)

    async def receive(self, sock, timeout=5):
        async with asyncio.timeout(timeout):
            return (await asyncio.get_running_loop().sock_recvfrom(sock, 65536))[0]

    async def assert_silent(self, sock):
        with self.assertRaises(TimeoutError):
            await self.receive(sock, 0.1)

    async def assert_echo(self, sock, relay, port, payload=b"ping"):
        await self.send(sock, datagram("127.0.0.1", port, payload), relay)
        self.assertEqual(
            await self.receive(sock), datagram("127.0.0.1", port, payload)
        )


class WaitingTests(UdpTestCase):
    """Datagrams that wait for the lookup of their host name."""

    async def flood(self, proxy, relay, payload, times):
        sock = self.udp_socket()
        for number in range(times):
            await self.send(sock, datagram(b"slow.example", 9, payload), relay)
            if number % 50 == 0:
                await asyncio.sleep(0.001)  # or the socket's buffer overflows

    async def test_small_datagrams_cannot_pile_up_without_limit(self):
        proxy = await self.start_proxy()
        _, relay = await self.associate(proxy)
        with mock.patch("socket.getaddrinfo", lambda *_, **__: time.sleep(1) or []):
            await self.flood(proxy, relay, b"x", 5000)
            await asyncio.sleep(0.05)
        # One byte each, so this is how many were let in.
        [connection] = proxy.connections.values()
        self.assertGreater(connection.sent, 500)
        self.assertLess(connection.sent, 2500)

    async def test_slow_lookup_is_given_up(self):
        port = await self.start_udp_echo()
        _, relay = await self.associate(await self.start_proxy())
        sock = self.udp_socket()
        real = socket.getaddrinfo

        def slow(host, *args, **options):
            time.sleep(0.4)
            return real("127.0.0.1", *args, **options)

        with (
            mock.patch("socket.getaddrinfo", slow),
            mock.patch("socks4mybox.udp.LOOKUP_TIMEOUT", 0.1),
        ):
            await self.send(sock, datagram(b"slow.example", port, b"late"), relay)
            with self.assertRaises(TimeoutError):
                await self.receive(sock, 0.8)


class RelayTests(UdpTestCase):
    async def test_ipv4_round_trip(self):
        port = await self.start_udp_echo()
        _, relay = await self.associate(await self.start_proxy())
        self.assertEqual(relay[0], "127.0.0.1")
        await self.assert_echo(self.udp_socket(), relay, port)

    async def test_large_datagram(self):
        port = await self.start_udp_echo()
        _, relay = await self.associate(await self.start_proxy())
        await self.assert_echo(self.udp_socket(), relay, port, b"x" * 60_000)

    async def test_ipv6_target(self):
        try:
            port = await self.start_udp_echo("::1")
        except OSError:
            self.skipTest("no IPv6 loopback here")
        _, relay = await self.associate(await self.start_proxy())
        sock = self.udp_socket()
        await self.send(sock, datagram("::1", port, b"six"), relay)
        self.assertEqual(await self.receive(sock), datagram("::1", port, b"six"))

    async def test_names_are_resolved_by_the_proxy_and_keep_their_order(self):
        port = await self.start_udp_echo()
        _, relay = await self.associate(await self.start_proxy())
        sock = self.udp_socket()
        real = socket.getaddrinfo
        lookups = []

        def fake(host, *args, **options):
            lookups.append(host)
            time.sleep(0.05)
            return real("127.0.0.1", *args, **options)

        with mock.patch("socket.getaddrinfo", fake):
            for number in b"123":
                message = datagram(b"game.example", port, bytes([number]))
                await self.send(sock, message, relay)
            answers = [(await self.receive(sock))[-1:] for _ in range(3)]
        self.assertEqual(answers, [b"1", b"2", b"3"])
        self.assertEqual(lookups, ["game.example"])

    async def test_lookalikes_of_addresses_never_block_on_a_lookup(self):
        port = await self.start_udp_echo()
        _, relay = await self.associate(await self.start_proxy())
        sock = self.udp_socket()
        names = ["999.1.1.1", "1.2", "a:b", "fe80::1%x"]
        lookups = []

        def fake(host, *args, **options):
            lookups.append(host)
            raise socket.gaierror(socket.EAI_NONAME, "unknown")

        with mock.patch("socket.getaddrinfo", fake):
            for name in names:
                await self.send(sock, datagram(name.encode(), port, b"?"), relay)
            await self.assert_echo(sock, relay, port)
            # On a busy machine the last one may still wait for its thread.
            async with asyncio.timeout(5):
                while len(lookups) < len(names):
                    await asyncio.sleep(0.01)
        self.assertCountEqual(lookups, names)

    async def test_one_socket_talks_to_many_destinations(self):
        ports = [await self.start_udp_echo(prefix=b"%d" % n) for n in range(3)]
        _, relay = await self.associate(await self.start_proxy())
        sock = self.udp_socket()
        for port in ports:
            await self.send(sock, datagram("127.0.0.1", port, b"hi"), relay)
        answers = {await self.receive(sock) for _ in ports}
        self.assertEqual(
            answers,
            {datagram("127.0.0.1", port, b"%dhi" % n) for n, port in enumerate(ports)},
        )

    async def test_unusable_datagrams_are_dropped_and_the_relay_goes_on(self):
        port = await self.start_udp_echo()
        _, relay = await self.associate(await self.start_proxy())
        sock = self.udp_socket()
        error = socket.gaierror(socket.EAI_NONAME, "unknown")
        with mock.patch("socket.getaddrinfo", side_effect=error):
            for data in (
                b"",
                b"\0\0",
                b"\0\0\0\x01\x7f",
                b"\0\0\0\x02aaaaaaaaaa",
                b"\0\0\0\x03\x09short",
                datagram(b"", port, b"empty name"),
                datagram(b"\xff\xfe", port, b"bad name"),
                datagram(b"nowhere.invalid", port, b"no such name"),
                datagram("127.0.0.1", port, b"part", fragment=1),
                datagram("127.0.0.1", 0, b"port zero"),
                datagram("255.255.255.255", port, b"broadcast"),
            ):
                await self.send(sock, data, relay)
            await self.assert_echo(sock, relay, port)
        await self.assert_silent(sock)


class AccessTests(UdpTestCase):
    async def test_other_machines_are_ignored(self):
        port = await self.start_udp_echo()
        _, relay = await self.associate(await self.start_proxy())
        try:
            stranger = self.udp_socket("127.0.0.2")
        except OSError:
            self.skipTest("only one loopback address here")
        await self.send(stranger, datagram("127.0.0.1", port, b"let me in"), relay)
        await self.assert_silent(stranger)
        await self.assert_echo(self.udp_socket(), relay, port)

    async def test_first_port_keeps_the_relay_while_in_use(self):
        port = await self.start_udp_echo()
        _, relay = await self.associate(await self.start_proxy())
        client, other = self.udp_socket(), self.udp_socket()
        with mock.patch("socks4mybox.udp.SETTLED_AFTER", 0):
            await self.assert_echo(client, relay, port)
            await self.send(other, datagram("127.0.0.1", port, b"mine now"), relay)
            await self.assert_silent(other)
            await self.assert_echo(client, relay, port)

    async def test_nobody_takes_over_a_quiet_relay(self):
        port = await self.start_udp_echo()
        proxy = await self.start_proxy()
        stream, relay = await self.associate(proxy)
        await self.assert_echo(self.udp_socket(), relay, port)
        other = self.udp_socket()
        with mock.patch("socks4mybox.udp.QUIET_AFTER", 0):
            await self.send(other, datagram("127.0.0.1", port, b"mine now"), relay)
            # The client is made to log in again instead.
            await self.assert_closed(stream)
        await self.assert_silent(other)
        details = [event.detail for event in proxy.events]
        self.assertIn("UDP port used by someone else", details)

    async def test_relay_ends_when_two_claim_it_at_the_start(self):
        port = await self.start_udp_echo()
        stream, relay = await self.associate(await self.start_proxy())
        await self.assert_echo(self.udp_socket(), relay, port)
        await self.send(self.udp_socket(), datagram("127.0.0.1", port, b"me"), relay)
        await self.assert_closed(stream)

    async def test_announced_port_is_the_only_one_accepted(self):
        port = await self.start_udp_echo()
        sock, other = self.udp_socket(), self.udp_socket()
        stream = await self.dial(await self.start_proxy())
        await self.exchange(stream, b"\x05\x01\x00", 2)
        request = ipv4_request(sock.getsockname()[1], command=3)
        reply = await self.exchange(stream, request, 10)
        relay = ("127.0.0.1", struct.unpack("!H", reply[8:])[0])
        await self.send(other, datagram("127.0.0.1", port, b"first"), relay)
        await self.assert_silent(other)
        await self.assert_echo(sock, relay, port)


class GuesserTests(UdpTestCase):
    """Someone at the client's address who tries the ports without a login."""

    async def start_with_ports(self, count=4):
        while True:
            first = random.randrange(20000, 60000)
            with contextlib.suppress(OSError):
                for port in range(first, first + count):
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                        sock.bind(("127.0.0.1", port))
                break
        ports = range(first, first + count)
        return await self.start_proxy(udp_ports=ports), ports

    async def try_all(self, sock, ports, target):
        for port in ports:
            await self.send(
                sock, datagram("127.0.0.1", target, b"guess"), ("127.0.0.1", port)
            )
        await asyncio.sleep(0.05)

    async def test_who_tried_unused_ports_cannot_take_or_end_a_session(self):
        target = await self.start_udp_echo()
        proxy, ports = await self.start_with_ports()
        guesser, client = self.udp_socket(), self.udp_socket()
        await self.try_all(guesser, ports, target)
        _, relay = await self.associate(proxy)
        await self.try_all(guesser, ports, target)
        await self.assert_silent(guesser)
        await self.assert_echo(client, relay, target)
        await self.try_all(guesser, ports, target)
        await self.assert_echo(client, relay, target)
        await self.assert_silent(guesser)

    async def test_a_new_socket_for_every_try_does_not_end_a_session(self):
        target = await self.start_udp_echo()
        proxy, ports = await self.start_with_ports()
        client = self.udp_socket()
        _, relay = await self.associate(proxy)
        await self.assert_echo(client, relay, target)
        for quiet_after in (30, 0):
            with mock.patch("socks4mybox.udp.QUIET_AFTER", quiet_after):
                # The one in use comes last, when the others have given it away.
                for port in sorted(ports, key=lambda port: port == relay[1]):
                    await self.try_all(self.udp_socket(), [port], target)
            await self.assert_echo(client, relay, target)

    async def test_a_client_may_go_on_sending_to_the_port_it_had(self):
        target = await self.start_udp_echo()
        proxy, _ = await self.start_with_ports(1)
        client = self.udp_socket()
        for _ in range(2):
            (_, writer), relay = await self.associate(proxy)
            await self.assert_echo(client, relay, target)
            writer.close()
            await asyncio.sleep(0.05)
            await self.try_all(client, [relay[1]], target)

    async def test_an_announced_port_wins_even_if_the_address_is_not_known(self):
        target = await self.start_udp_echo()
        client, other = self.udp_socket(), self.udp_socket()
        stream = await self.dial(await self.start_proxy())
        await self.exchange(stream, b"\x05\x01\x00", 2)
        request = ipv4_request(client.getsockname()[1], "0.0.0.0", command=3)
        reply = await self.exchange(stream, request, 10)
        relay = ("127.0.0.1", struct.unpack("!H", reply[8:])[0])
        await self.assert_echo(other, relay, target)  # it could be the client
        await self.assert_echo(client, relay, target)
        await self.send(other, datagram("127.0.0.1", target, b"mine"), relay)
        await self.assert_silent(other)
        await self.assert_echo(client, relay, target)

    async def test_an_announced_port_that_is_wrong_does_no_harm(self):
        # A NAT may have changed it on the way.
        target = await self.start_udp_echo()
        stream = await self.dial(await self.start_proxy())
        await self.exchange(stream, b"\x05\x01\x00", 2)
        request = ipv4_request(9, "192.168.7.7", command=3)
        reply = await self.exchange(stream, request, 10)
        relay = ("127.0.0.1", struct.unpack("!H", reply[8:])[0])
        await self.assert_echo(self.udp_socket(), relay, target)


class LifetimeTests(UdpTestCase):
    async def assert_port_freed(self, address):
        async with asyncio.timeout(5):
            while True:
                with contextlib.suppress(OSError), socket.socket(
                    socket.AF_INET, socket.SOCK_DGRAM
                ) as sock:
                    sock.bind(address)
                    return
                await asyncio.sleep(0.01)

    async def test_relay_ends_with_its_control_connection(self):
        proxy = await self.start_proxy()
        (_, writer), relay = await self.associate(proxy)
        writer.close()
        await self.assert_port_freed(relay)
        self.assertEqual(proxy.connections, {})

    async def test_relay_ends_with_the_proxy(self):
        proxy = await self.start_proxy()
        stream, relay = await self.associate(proxy)
        await proxy.close()
        await self.assert_closed(stream)
        await self.assert_port_freed(relay)

    async def test_ports_come_from_the_range_until_it_is_used_up(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            first = sock.getsockname()[1]
        proxy = await self.start_proxy(udp_ports=range(first, first + 1))
        (_, writer), relay = await self.associate(proxy)
        self.assertEqual(relay[1], first)
        stream, reply = await self.connect_reply(proxy)
        self.assertEqual(reply[1], 1)
        self.assertEqual([event.kind for event in proxy.events], ["failed"])
        self.assertEqual(proxy.opened, 1)
        await self.assert_closed(stream)
        writer.close()
        async with asyncio.timeout(5):
            while proxy.connections:
                await asyncio.sleep(0.01)
        _, relay = await self.associate(proxy)
        self.assertEqual(relay[1], first)

    async def test_announced_address(self):
        proxy = await self.start_proxy(udp_address="192.0.2.7")
        _, relay = await self.associate(proxy)
        self.assertEqual(relay[0], "192.0.2.7")

    async def test_relay_is_counted_and_ends_with_its_user(self):
        port = await self.start_udp_echo(prefix=b"re: ")
        proxy = await self.start_proxy(users={"alice": "s3cret"})
        stream = await self.dial(proxy)
        await self.exchange(stream, PASSWORD_HELLO, 2)
        await self.exchange(stream, login(b"alice", b"s3cret"), 2)
        reply = await self.exchange(stream, ASSOCIATE, 10)
        relay = ("127.0.0.1", struct.unpack("!H", reply[8:])[0])
        sock = self.udp_socket()
        await self.send(sock, datagram("127.0.0.1", port, b"hi"), relay)
        await self.receive(sock)

        (connection,) = proxy.connections.values()
        self.assertEqual((connection.udp, connection.user), (True, "alice"))
        self.assertEqual((connection.host, connection.port), ("127.0.0.1", port))
        self.assertEqual((connection.sent, connection.received), (2, 6))
        self.assertEqual((proxy.opened, proxy.sent, proxy.received), (1, 2, 6))

        proxy.remove_user("alice")
        await self.assert_closed(stream)
        event = proxy.events[-1]
        self.assertEqual((event.kind, event.target), ("closed", f"UDP 127.0.0.1:{port}"))
        self.assertEqual((event.sent, event.received), (2, 6))
