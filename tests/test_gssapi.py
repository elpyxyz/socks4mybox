"""GSSAPI logins (RFC 1961) against a real KDC. Skipped where there is none."""

import asyncio
import os
import shutil
import struct
import subprocess
import unittest
from unittest import mock

from tests import kerberos
from tests.test_server import (
    NO_AUTH_HELLO,
    PASSWORD_HELLO,
    ServerTestCase,
    free_port,
    ipv4_request,
    login,
)

try:
    import gssapi
except ImportError:
    gssapi = None

from socks4mybox.gssapi_login import GssapiLogin, ProtectedWriter, ProtectionError

GSSAPI_HELLO = b"\x05\x01\x01"
ABORT = b"\x01\xff"
ASSOCIATE = ipv4_request(0, "0.0.0.0", command=3)
AUTHENTICATE, PROTECTION, DATA = 1, 2, 3


def message(kind, token):
    return struct.pack("!BBH", 1, kind, len(token)) + token


class ProtectedWriterTests(unittest.TestCase):
    """Without the gssapi package or a KDC."""

    def test_a_message_that_cannot_be_protected(self):
        class ExpiredError(Exception):
            pass

        context = mock.Mock()
        context.get_wrap_size_limit.return_value = 1000
        context.wrap.side_effect = ExpiredError("the context has expired")
        raw = mock.Mock()
        writer = ProtectedWriter(raw, context, True, ExpiredError)
        with self.assertRaisesRegex(ProtectionError, "has expired"):
            writer.write(b"hello")
        raw.write.assert_not_called()


@unittest.skipUnless(gssapi, "the gssapi package is not installed")
@unittest.skipUnless(kerberos.AVAILABLE, "no Kerberos server installed")
class GssapiTestCase(ServerTestCase):
    @classmethod
    def setUpClass(cls):
        cls.realm = kerberos.Realm("alice", "bob")
        cls.addClassCleanup(cls.realm.close)
        patch = mock.patch.dict(os.environ, cls.realm.environment)
        patch.start()
        cls.addClassCleanup(patch.stop)

    async def start_gssapi_proxy(self, *, users=None, **options):
        options = {"keytab": self.realm.keytab} | options
        return await self.start_proxy(users=users, gssapi=GssapiLogin(**options))

    def client_context(self, user="alice"):
        service = gssapi.Name(kerberos.SERVICE, gssapi.NameType.kerberos_principal)
        flags = gssapi.RequirementFlag
        return gssapi.SecurityContext(
            name=service,
            creds=gssapi.Credentials(
                usage="initiate", store={"ccache": self.realm.cache(user)}
            ),
            # What RFC 1961 has clients ask for, less delegation.
            flags=flags.mutual_authentication
            | flags.replay_detection
            | flags.out_of_sequence_detection,
            usage="initiate",
        )

    async def read_message(self, stream, kind):
        async with asyncio.timeout(5):
            version, got, size = struct.unpack("!BBH", await stream[0].readexactly(4))
            self.assertEqual((version, got), (1, kind))
            return await stream[0].readexactly(size)

    async def authenticate(self, proxy, user="alice"):
        stream = await self.dial(proxy)
        self.assertEqual(await self.exchange(stream, GSSAPI_HELLO, 2), b"\x05\x01")
        context = self.client_context(user)
        stream[1].write(message(AUTHENTICATE, context.step()))
        context.step(await self.read_message(stream, AUTHENTICATE))
        self.assertTrue(context.complete)
        return stream, context

    async def agree(self, stream, context, level):
        token = context.wrap(bytes([level]), False).message
        stream[1].write(message(PROTECTION, token))
        answer = context.unwrap(await self.read_message(stream, PROTECTION))
        self.assertFalse(answer.encrypted)
        return answer.message

    def send(self, stream, context, data, encrypt=True):
        stream[1].write(message(DATA, context.wrap(data, encrypt).message))

    async def receive(self, stream, context, size, encrypted=True):
        data = b""
        while len(data) < size:
            result = context.unwrap(await self.read_message(stream, DATA))
            self.assertEqual(result.encrypted, encrypted)
            data += result.message
        return data

    async def open_tunnel(self, proxy, port, level=2, user="alice"):
        stream, context = await self.authenticate(proxy, user)
        self.assertEqual(await self.agree(stream, context, level), bytes([level]))
        self.send(stream, context, ipv4_request(port), level == 2)
        reply = await self.receive(stream, context, 10, level == 2)
        self.assertEqual(reply[:2], b"\x05\x00")
        return stream, context


class TunnelTests(GssapiTestCase):
    async def test_each_level_protects_the_request_and_the_data(self):
        port = await self.start_echo()
        proxy = await self.start_gssapi_proxy()
        for level in (1, 2):
            with self.subTest(level=level):
                stream, context = await self.open_tunnel(proxy, port, level)
                self.send(stream, context, b"hello", level == 2)
                answer = await self.receive(stream, context, 5, level == 2)
                self.assertEqual(answer, b"hello")

    async def test_selective_protection_is_answered_with_encryption(self):
        stream, context = await self.authenticate(await self.start_gssapi_proxy())
        self.assertEqual(await self.agree(stream, context, 3), b"\x02")

    async def test_connection_is_listed_under_the_principal(self):
        port = await self.start_echo()
        proxy = await self.start_gssapi_proxy()
        await self.open_tunnel(proxy, port)
        (connection,) = proxy.connections.values()
        self.assertEqual(connection.user, f"alice@{kerberos.REALM}")

    async def test_large_transfer_arrives_intact(self):
        port = await self.start_echo()
        stream, context = await self.open_tunnel(await self.start_gssapi_proxy(), port)
        payload = bytes(range(256)) * 4_000

        async def send():
            for start in range(0, len(payload), 60_000):
                self.send(stream, context, payload[start : start + 60_000])
                await stream[1].drain()
            stream[1].write_eof()

        async with asyncio.timeout(20):
            _, received = await asyncio.gather(
                send(), self.receive(stream, context, len(payload))
            )
        self.assertEqual(received, payload)
        await self.assert_closed(stream)

    async def test_empty_message_does_not_end_the_stream(self):
        port = await self.start_echo()
        stream, context = await self.open_tunnel(await self.start_gssapi_proxy(), port)
        self.send(stream, context, b"")
        self.send(stream, context, b"hello")
        self.assertEqual(await self.receive(stream, context, 5), b"hello")

    async def test_failed_request_is_answered_under_protection(self):
        proxy = await self.start_gssapi_proxy()
        stream, context = await self.authenticate(proxy)
        await self.agree(stream, context, 2)
        self.send(stream, context, ipv4_request(free_port()))
        reply = await self.receive(stream, context, 10)
        self.assertEqual(reply[:2], b"\x05\x05")
        await self.assert_closed(stream)


class UdpTests(GssapiTestCase):
    async def test_refused_when_datagrams_would_need_protection(self):
        proxy = await self.start_gssapi_proxy()
        for level in (1, 2):
            with self.subTest(level=level):
                stream, context = await self.authenticate(proxy)
                await self.agree(stream, context, level)
                self.send(stream, context, ASSOCIATE, level == 2)
                reply = await self.receive(stream, context, 10, level == 2)
                self.assertEqual(reply[:2], b"\x05\x07")
                await self.assert_closed(stream)

    async def test_works_for_clients_that_agreed_on_no_protection(self):
        proxy = await self.start_gssapi_proxy(allow_unprotected=True)
        stream, context = await self.authenticate(proxy)
        await self.agree(stream, context, 0)
        reply = await self.exchange(stream, ASSOCIATE, 10)
        self.assertEqual(reply[:2], b"\x05\x00")


class TamperingTests(GssapiTestCase):
    async def assert_dropped(self, make_messages):
        received = []

        async def record(reader, writer):
            while data := await reader.read(65536):
                received.append(data)

        port = await self.start_target(record)
        stream, context = await self.open_tunnel(await self.start_gssapi_proxy(), port)
        with self.assertNoLogs("socks4mybox", "ERROR"):
            stream[1].write(make_messages(context))
            await self.assert_closed(stream)
        return b"".join(received)

    async def test_altered_message(self):
        def altered(context):
            token = bytearray(context.wrap(b"hello", True).message)
            token[-1] ^= 1
            return message(DATA, bytes(token))

        self.assertEqual(await self.assert_dropped(altered), b"")

    async def test_replayed_message(self):
        def replayed(context):
            return message(DATA, context.wrap(b"hello", True).message) * 2

        self.assertEqual(await self.assert_dropped(replayed), b"hello")

    async def test_unencrypted_message_where_encryption_was_agreed(self):
        def unencrypted(context):
            return message(DATA, context.wrap(b"hello", False).message)

        self.assertEqual(await self.assert_dropped(unencrypted), b"")

    async def test_plain_bytes(self):
        await self.assert_dropped(lambda context: b"GET / HTTP/1.1\r\n\r\n")

    async def test_connection_cut_inside_a_message(self):
        port = await self.start_echo()
        stream, _ = await self.open_tunnel(await self.start_gssapi_proxy(), port)
        with self.assertNoLogs("socks4mybox", "ERROR"):
            stream[1].write(message(DATA, bytes(100))[:50])
            stream[1].write_eof()
            await self.assert_closed(stream)


class LoginTests(GssapiTestCase):
    async def test_invalid_token_is_aborted_and_recorded(self):
        proxy = await self.start_gssapi_proxy()
        stream = await self.dial(proxy)
        await self.exchange(stream, GSSAPI_HELLO, 2)
        answer = await self.exchange(stream, message(AUTHENTICATE, b"rubbish"), 2)
        self.assertEqual(answer, ABORT)
        await self.assert_closed(stream)
        self.assertEqual([event.kind for event in proxy.events], ["login"])

    async def test_only_listed_principals_may_log_in(self):
        alice = f"alice@{kerberos.REALM}"
        proxy = await self.start_gssapi_proxy(principals=[alice])
        await self.open_tunnel(proxy, await self.start_echo())
        stream = await self.dial(proxy)
        await self.exchange(stream, GSSAPI_HELLO, 2)
        token = self.client_context("bob").step()
        answer = await self.exchange(stream, message(AUTHENTICATE, token), 2)
        self.assertEqual(answer, ABORT)
        self.assertEqual(proxy.events[-1].user, f"bob@{kerberos.REALM}")

    async def test_unprotected_level_is_refused_by_default(self):
        stream, context = await self.authenticate(await self.start_gssapi_proxy())
        token = context.wrap(b"\x00", False).message
        answer = await self.exchange(stream, message(PROTECTION, token), 2)
        self.assertEqual(answer, ABORT)
        await self.assert_closed(stream)

    async def test_unprotected_level_when_allowed(self):
        port = await self.start_echo()
        proxy = await self.start_gssapi_proxy(allow_unprotected=True)
        stream, context = await self.authenticate(proxy)
        self.assertEqual(await self.agree(stream, context, 0), b"\x00")
        reply = await self.exchange(stream, ipv4_request(port), 10)
        self.assertEqual(reply[:2], b"\x05\x00")
        self.assertEqual(await self.exchange(stream, b"hello", 5), b"hello")

    async def test_unknown_or_malformed_level(self):
        proxy = await self.start_gssapi_proxy(allow_unprotected=True)
        for level in (b"\x04", b"", b"\x01\x02"):
            with self.subTest(level=level):
                stream, context = await self.authenticate(proxy)
                token = context.wrap(level, False).message
                answer = await self.exchange(stream, message(PROTECTION, token), 2)
                self.assertEqual(answer, ABORT)

    async def test_other_methods_are_refused_without_users(self):
        proxy = await self.start_gssapi_proxy()
        for hello in (NO_AUTH_HELLO, PASSWORD_HELLO):
            stream = await self.dial(proxy)
            self.assertEqual(await self.exchange(stream, hello, 2), b"\x05\xff")

    async def test_passwords_work_alongside(self):
        proxy = await self.start_gssapi_proxy(users={"alice": "pw"})
        stream = await self.dial(proxy)
        self.assertEqual(await self.exchange(stream, PASSWORD_HELLO, 2), b"\x05\x02")
        answer = await self.exchange(stream, login(b"alice", b"pw"), 2)
        self.assertEqual(answer, b"\x01\x00")
        await self.open_tunnel(proxy, await self.start_echo())

    async def test_gssapi_is_preferred_over_a_password(self):
        proxy = await self.start_gssapi_proxy(users={"alice": "pw"})
        stream = await self.dial(proxy)
        self.assertEqual(await self.exchange(stream, b"\x05\x02\x02\x01", 2), b"\x05\x01")

    async def test_curl(self):
        curl = shutil.which("curl")
        version = curl and subprocess.check_output([curl, "--version"], text=True)
        if not version or "GSS-API" not in version:
            self.skipTest("no curl with GSS-API support")

        async def answer(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.0 200 OK\r\n\r\nhello")

        port = await self.start_target(answer)
        for allowed in (True, False):
            with self.subTest(allow_unprotected=allowed):
                proxy = await self.start_gssapi_proxy(allow_unprotected=allowed)
                process = await asyncio.create_subprocess_exec(
                    curl, "-sS", "--max-time", "10", "--noproxy", "",
                    "--socks5-gssapi", "--socks5-gssapi-service", "socks",
                    "--proxy", f"socks5h://localhost:{proxy.addresses[0][1]}",
                    f"http://127.0.0.1:{port}/",
                    env=os.environ | {"KRB5CCNAME": self.realm.cache("alice")},
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )  # fmt: skip
                output, errors = await process.communicate()
                if (
                    b"per-message authentication is not supported" in errors  # 8.5.0
                    # 8.18.0 ignores the service name, and fails later on without that
                    or b"Server rcmd/" in errors
                ):
                    self.skipTest("this curl has a bug that breaks its GSSAPI login")
                self.assertEqual(output, b"hello" if allowed else b"", errors)

    def test_unusable_keytab_is_reported_at_startup(self):
        with self.assertRaises(ValueError):
            GssapiLogin(self.realm.path("missing.keytab"))


class DefaultTests(ServerTestCase):
    async def test_gssapi_is_off_by_default(self):
        for users in (None, {"alice": "pw"}):
            stream = await self.dial(await self.start_proxy(users=users))
            self.assertEqual(await self.exchange(stream, GSSAPI_HELLO, 2), b"\x05\xff")

    def test_missing_package_is_explained(self):
        with mock.patch.dict("sys.modules", {"gssapi": None}):
            with self.assertRaisesRegex(ValueError, "pip install"):
                GssapiLogin("any.keytab")


if __name__ == "__main__":
    unittest.main()
