"""The agent against a small control center, with real certificates and connections."""

import asyncio
import contextlib
import json
import shutil
import ssl
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from socks4mybox import agent, identity
from socks4mybox.agent import Agent
from socks4mybox.identity import IdentityError, JoinCode, KeyFolder, NewKey
from socks4mybox.settings import Settings
from tests.control_center import DAY, Authority, ControlCenter
from tests.test_server import ServerTestCase


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command")
class AgentTests(ServerTestCase):
    async def asyncSetUp(self):
        # Refused handshakes are what many of these tests are about.
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: None)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.keys = self.folder / "keys"
        self.center = await self.start_center("center")
        self.address = ("127.0.0.1", self.center.port)
        self.proxy = await self.start_proxy(users={"alice": "s3cret"})

    async def start_center(self, name, host="127.0.0.1"):
        center = ControlCenter(self.folder / name, host)
        await center.start()
        self.addCleanup(center.stop)
        return center

    def agent(self, code=""):
        return Agent(self.proxy, str(self.keys), code)

    async def join(self):
        """Return an agent that has joined and reported once."""
        joined = self.agent(self.center.add_box("home"))
        await joined._report(self.address)
        return joined

    def files(self):
        return sorted(path.name for path in self.keys.glob("*/*"))

    async def test_a_box_joins_and_reports_totals_only(self):
        self.proxy.opened, self.proxy.sent, self.proxy.received = 3, 100, 2000
        await self.join()
        self.assertEqual(self.center.asked, ["/v1/ca", "/v1/join", "/v1/report"])
        ((box, report),) = self.center.reports
        self.assertEqual(box, "home")
        self.assertGreater(report.pop("started"), 0)
        # Anything new here is something more that leaves the box: see docs/control-center.md.
        self.assertEqual(
            report,
            {
                "version": "0.1.0",
                "open": 0,
                "opened": 3,
                "sent": 100,
                "received": 2000,
                "users": 1,
                "needs_login": True,
                "local": False,
            },
        )

    async def test_only_the_owner_can_read_the_key(self):
        await self.join()
        self.assertEqual(self.files(), ["box.pem", "ca.pem"])
        for path in (*self.keys.glob("*"), *self.keys.glob("*/*")):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o077, 0, path)

    async def test_after_a_restart_it_does_not_join_again(self):
        code = self.center.add_box("home")
        for text in (code, code, ""):  # the code may stay in .env, or be deleted
            await self.agent(text)._report(self.address)
        self.assertEqual(self.center.asked.count("/v1/join"), 1)
        self.assertEqual(len(self.center.reports), 3)

    async def test_another_code_makes_it_another_box(self):
        await self.join()
        await self.agent(self.center.add_box("office"))._report(self.address)
        self.assertEqual([box for box, _ in self.center.reports], ["home", "office"])
        self.assertEqual(self.files(), ["box.pem", "ca.pem"])

    async def test_a_code_works_for_one_box_only(self):
        code = self.center.add_box("home")
        await self.agent(code)._report(self.address)
        shutil.rmtree(self.keys)  # a second box, with the same image and code
        with self.assertRaisesRegex(agent.Refused, "refused /v1/join with status 403"):
            await self.agent(code)._report(self.address)

    async def test_joining_goes_on_after_a_lost_answer(self):
        joining = self.agent(self.center.add_box("home"))
        with (
            mock.patch.object(joining._keys, "save", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            await joining._report(self.address)
        await joining._report(self.address)
        self.assertEqual(len(self.center.reports), 1)

    async def test_without_a_code_it_sends_nothing(self):
        with self.assertLogs(agent.log, "INFO") as logs:
            await self.agent()._report(self.address)
        self.assertEqual(self.center.asked, [])
        self.assertIn("waiting for a join code", logs.output[0])

    async def test_an_impostor_gets_no_secret(self):
        code = self.center.add_box("home")
        impostor = await self.start_center("impostor")
        with self.assertRaisesRegex(IdentityError, "nothing was sent"):
            await self.agent(code)._report(("127.0.0.1", impostor.port))
        self.assertEqual(impostor.asked, ["/v1/ca"])
        self.assertFalse(self.keys.exists())

    async def test_an_impostor_with_the_real_authority_gets_no_secret(self):
        # What /v1/ca answers is no secret, so an impostor can pass it on.
        code = self.center.add_box("home")
        impostor = await self.start_center("impostor")
        impostor.authority.pem = self.center.authority.pem
        with self.assertRaises(ssl.SSLCertVerificationError):
            await self.agent(code)._report(("127.0.0.1", impostor.port))
        self.assertEqual(impostor.asked, ["/v1/ca"])

    async def test_a_joined_box_reports_to_no_impostor(self):
        joined = await self.join()
        impostor = await self.start_center("impostor")
        with self.assertRaises(ssl.SSLCertVerificationError):
            await joined._report(("127.0.0.1", impostor.port))
        self.assertEqual(impostor.asked, [])

    async def test_a_box_cannot_pose_as_the_control_center(self):
        joined = await self.join()
        (box,) = self.keys.glob("*/box.pem")
        await self.pose(joined, box)

    async def test_the_certificate_must_be_for_the_address(self):
        joined = await self.join()
        await self.pose(joined, self.center.authority.server_certificate("192.0.2.1"))

    async def pose(self, joined, certificate):
        """Have a server with this certificate of the real authority take over."""
        impostor = await self.start_center("impostor")
        impostor.stop()
        impostor.certificate = certificate
        await impostor.start()
        with self.assertRaises(ssl.SSLCertVerificationError):
            await joined._report(("127.0.0.1", impostor.port))
        self.assertEqual(impostor.asked, [])

    async def test_reports_need_a_certificate(self):
        tls = identity.trusting(self.center.authority.pem)
        with self.assertRaisesRegex(agent.Refused, "401"):
            await agent._ask(self.address, tls, "POST", "/v1/report", {})
        self.assertEqual(self.center.reports, [])

    async def test_a_certificate_from_another_authority_is_refused(self):
        await self.join()
        (box,) = self.keys.glob("*/box.pem")
        other = Authority(self.folder / "other")
        key = NewKey.make()
        box.write_text(
            key.private + other.sign(key.request, "home", "extendedKeyUsage=clientAuth\n")
        )
        with self.assertRaisesRegex(agent.Refused, "hung up"):
            await self.agent()._report(self.address)
        self.assertEqual(len(self.center.reports), 1)

    async def test_a_removed_box_is_refused(self):
        joined = await self.join()
        self.center.removed.add("home")
        with self.assertRaisesRegex(agent.Refused, "403"):
            await joined._report(self.address)

    async def test_a_certificate_is_renewed_in_time_with_a_new_key(self):
        self.center.lifetime = {"begins": -3 * DAY, "ends": DAY}
        code = self.center.add_box("home")
        joining = self.agent(code)
        real = joining._keys.renew
        old = []

        def renew(*arguments):
            (path,) = self.keys.glob("*/box.pem")
            old.append(path.read_text())
            return real(*arguments)

        with mock.patch.object(joining._keys, "renew", renew):
            await joining._report(self.address)
        self.assertEqual(self.center.asked[-1], "/v1/renew")
        (path,) = self.keys.glob("*/box.pem")
        keys = [identity._block(text, "PRIVATE KEY") for text in (*old, path.read_text())]
        self.assertNotEqual(*keys)
        self.center.lifetime = {}
        await joining._report(self.address)  # renews once more, for a full day
        await joining._report(self.address)
        await self.agent()._report(self.address)
        self.assertEqual(self.center.asked.count("/v1/renew"), 2)

    async def test_an_expired_certificate_needs_a_new_code(self):
        self.center.lifetime = {"begins": -2 * DAY, "ends": -DAY}
        with self.assertRaisesRegex(IdentityError, "expired"):
            await self.join()
        self.center.lifetime = {}
        await self.join()
        self.assertEqual(len(self.center.reports), 1)

    async def test_a_certificate_for_another_key_is_not_kept(self):
        joined = await self.join()
        (path,) = self.keys.glob("*/box.pem")
        before = path.read_text()
        with self.assertRaisesRegex(IdentityError, "does not work"):
            KeyFolder(self.keys).renew(joined._identity, NewKey.make(), before)
        self.assertEqual(path.read_text(), before)
        self.assertEqual(self.files(), ["box.pem", "ca.pem"])

    async def run_agent(self, running):
        task = asyncio.create_task(running.run())

        async def stop():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

        self.addAsyncCleanup(stop)
        return task

    async def until(self, condition):
        async with asyncio.timeout(10):
            while not condition():
                await asyncio.sleep(0.02)

    async def test_it_follows_the_address_in_the_settings(self):
        with mock.patch.object(agent, "NOTICE_SECONDS", 0.02):
            task = await self.run_agent(self.agent(self.center.add_box("home")))
            await asyncio.sleep(0.1)
            self.assertEqual(self.center.asked, [])
            self.proxy.configure(
                Settings(
                    control_center_host=self.address[0], control_center_port=self.address[1]
                )
            )
            await self.until(lambda: self.center.reports)
        self.assertFalse(task.done())

    async def test_no_failure_ends_it_or_shows_the_secret(self):
        code = self.center.add_box("home")
        self.proxy.configure(
            Settings(control_center_host=self.address[0], control_center_port=self.address[1])
        )
        running = self.agent(code)
        errors = [
            OSError("no route"), TimeoutError(), IdentityError("bad"), RuntimeError("bug"),
        ]  # fmt: skip
        real = agent._ask

        async def ask(*arguments):
            if errors:
                raise errors.pop(0)
            return await real(*arguments)

        with (
            mock.patch.object(agent, "_ask", ask),
            mock.patch.object(agent, "REPORT_SECONDS", 0.001),
            self.assertLogs(agent.log, "DEBUG") as logs,
        ):
            await self.run_agent(running)
            await self.until(lambda: self.center.reports)
        self.assertNotIn(JoinCode.parse(code).secret, "\n".join(logs.output))
        self.assertNotIn(JoinCode.parse(code).secret, repr(JoinCode.parse(code)))

    async def test_answers_that_make_no_sense(self):
        tls = identity.trusting_nobody_yet()
        for answer in ("SSH-2.0\r\n\r\n", "", "HTTP/1.0 302 -\r\nLocation: /\r\n\r\n",
                       "HTTP/1.0 200 -\r\n\r\n" + "x" * agent.MAX_ANSWER):  # fmt: skip

            async def serve(reader, writer):
                await reader.readuntil(b"\r\n\r\n")
                writer.write(answer.encode())
                writer.close()

            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.center.certificate)
            server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=context)
            self.addCleanup(server.close)
            address = server.sockets[0].getsockname()[:2]
            with self.subTest(answer[:20]), self.assertRaises(agent.Refused):
                await agent._ask(address, tls, "GET", "/v1/ca")
        for body in ("", "[]", "{}", '{"certificate": 1}', "[" * 60000):
            with self.subTest(body[:20]), self.assertRaises(agent.Refused):
                agent._certificate(body.encode())


class JoinCodeTests(unittest.TestCase):
    def test_parts(self):
        code = JoinCode.parse(f" s4mb1-{'ab' * 32}-a_b-c{'d' * 20}\n")
        self.assertEqual(code.fingerprint, "ab" * 32)
        self.assertEqual(code.secret, "a_b-c" + "d" * 20)

    def test_bad_ones(self):
        for text in ("", "secret", f"s4mb1-{'ab' * 32}", f"s4mb1-{'ab' * 32}-short",
                     f"s4mb1-{'AB' * 32}-{'d' * 30}", f"s4mb1-{'ab' * 32}-{'d' * 30}/../x"):  # fmt: skip
            with self.subTest(text), self.assertRaises(IdentityError):
                JoinCode.parse(text)


if __name__ == "__main__":
    unittest.main()
