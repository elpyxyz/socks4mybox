"""Wire format checks that do not depend on the machine having IPv6."""

import asyncio
import ipaddress
import unittest

from socks4mybox import protocol


class Ipv6Tests(unittest.IsolatedAsyncioTestCase):
    address = ipaddress.ip_address("2001:db8::7")

    async def test_request(self):
        reader = asyncio.StreamReader()
        reader.feed_data(b"\x05\x01\x00\x04" + self.address.packed + b"\x01\xbb")
        self.assertEqual(
            await protocol.read_request(reader), (1, "2001:db8::7", 443)
        )

    def test_datagram(self):
        data = b"\0\0\0\x04" + self.address.packed + b"\x01\xbbhello"
        self.assertEqual(protocol.decode_datagram(data), ("2001:db8::7", 443, b"hello"))
        self.assertEqual(protocol.encode_datagram("2001:db8::7", 443, b"hello"), data)

    def test_reply(self):
        expected = b"\x05\x00\x00\x04" + self.address.packed + b"\x01\xbb"
        for host in ("2001:db8::7", "2001:db8::7%eth0"):
            with self.subTest(host=host):
                self.assertEqual(
                    protocol.encode_reply(protocol.Reply.SUCCEEDED, host, 443), expected
                )
