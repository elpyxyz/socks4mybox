"""The agent against a small control center, with real certificates and connections."""

import asyncio
import contextlib
import json
import logging
import shutil
import ssl
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from socks4mybox import __version__, agent, center, identity, report
from socks4mybox.agent import Agent
from socks4mybox.database import Database, day_of
from socks4mybox.logs import PRIVATE, LogBook
from socks4mybox.identity import IdentityError, JoinCode, KeyFolder, NewKey
from socks4mybox.records import Event, Usage
from socks4mybox.settings import Settings
from tests.control_center import DAY, Authority, ControlCenter
from tests.test_server import ServerTestCase, ipv4_request


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command")
class AgentTestCase(ServerTestCase):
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

    def agent(self, code="", database=None):
        self.proxy.configure(Settings(control_center_host="127.0.0.1"))
        return Agent(self.proxy, str(self.keys), code, database)

    async def join(self):
        """Return an agent that has joined and reported once."""
        joined = self.agent(self.center.add_box("box-1"))
        self.codes = [joined._join_code]
        await joined._report(self.address)
        return joined

    def files(self):
        return sorted(path.name for path in self.keys.glob("*/*"))

    async def until(self, condition):
        async with asyncio.timeout(10):
            while not condition():
                await asyncio.sleep(0.02)


class AgentTests(AgentTestCase):
    async def test_a_box_joins_and_reports(self):
        self.proxy.opened, self.proxy.sent, self.proxy.received = 3, 100, 2000
        await self.join()
        self.assertEqual(self.center.asked, ["/v1/ca", "/v1/join", "/v1/report"])
        ((box, report),) = self.center.reports
        self.assertEqual(box, "box-1")
        self.assertGreater(report.pop("started"), 0)
        self.assertEqual(
            sorted(report.pop("system")), ["arch", "booted", "os", "os_id", "os_like"]
        )
        # Anything new, also in the settings, is something more that leaves the box. It
        # must be no secret, and be in docs/control-center.md.
        self.assertEqual(
            sorted(report.pop("settings")),
            [
                "anonymous", "block_networks", "connections_in_total",
                "connections_per_user", "control_center_host", "control_center_orders",
                "control_center_port", "control_center_report", "private_network",
                "udp_address", "wrong_passwords",
            ],
        )  # fmt: skip
        self.assertEqual(
            report,
            {
                "report": "all",
                "version": __version__,
                "open": 0,
                "user_count": 1,
                "opened": 3,
                "sent": 100,
                "received": 2000,
                "users": ["alice"],
                "needs_login": True,
                "local": False,
                "connections": [],
                "events": [],
                "dropped": 0,
                "logs": [],
                "traffic": [],
                "orders": "refuse",
                "machine": "refuse",
                "done": [],
            },
        )

    async def test_connections_and_events_but_no_passwords(self):
        self.proxy = await self.start_proxy(users={"alice": "s3cret-pw"})
        joined = await self.join()
        self.proxy.configure(Settings(allow_private=True, control_center_host="127.0.0.1"))
        await self.socks_login(self.proxy, "mallory", "wr0ng-pw")
        (reader, writer), _ = await self.socks_login(self.proxy, "alice", "s3cret-pw")
        port = await self.start_echo()
        await self.exchange((reader, writer), ipv4_request(port), 10)
        await self.exchange((reader, writer), b"hello", 5)
        await joined._report(self.address)
        writer.close()
        await self.until(lambda: not self.proxy.connections)
        await joined._report(self.address)
        first, second = (report for _, report in self.center.reports[-2:])
        connection, login = first["connections"][0], first["events"][0]
        self.assertEqual(
            (connection["user"], connection["host"], connection["port"], connection["sent"]),
            ("alice", "127.0.0.1", port, 5),
        )
        self.assertEqual((login["kind"], login["user"]), ("login", None))
        (closed,) = second["events"]
        self.assertEqual((closed["kind"], closed["target"]), ("closed", f"127.0.0.1:{port}"))
        self.assertEqual((login["id"], closed["id"]), (1, 2))
        code = JoinCode.parse(self.codes[0])
        for secret in ("s3cret-pw", "wr0ng-pw", "mallory", "scrypt", "PRIVATE KEY", code.secret):
            self.assertNotIn(secret, json.dumps(self.center.reports))

    async def test_a_refused_login_has_a_name_only_if_it_is_a_users(self):
        joined = await self.join()
        for name in ("alice", "typed-pw", None):
            self.proxy._add(Event("login", "192.0.2.1", name, detail="wrong login"))
        self.assertEqual([event.user for event in self.proxy.events], ["alice", "typed-pw", None])
        self.assertNotIn("typed-pw", repr(joined._reports._waiting))
        await joined._report(self.address)
        events = self.center.reports[-1][1]["events"]
        self.assertEqual([event["user"] for event in events], ["alice", None, None])

    async def test_a_preview_of_the_logs_without_names_nobody_has(self):
        logs = LogBook()
        logger = logging.getLogger("socks4mybox.logins")
        logger.addHandler(logs)
        self.addCleanup(logger.removeHandler, logs)
        self.proxy.configure(Settings(control_center_host="127.0.0.1"))
        reporting = Agent(self.proxy, str(self.keys), logs=logs)
        for _ in range(report.LOGS_PER_REPORT):
            await self.socks_login(self.proxy, "alice", "wrong")
        await self.socks_login(self.proxy, "hunter2", "wrong")
        sent = (await reporting.report())["logs"]
        self.assertEqual(len(sent), report.LOGS_PER_REPORT)
        self.assertEqual(sorted(sent[0]), ["event", "message", "severity", "time", "user"])
        self.assertEqual((sent[0]["user"], sent[-1]["user"]), ("alice", None))
        self.assertIn("'alice'", sent[0]["message"])
        self.assertEqual((sent[-1]["event"], sent[-1]["message"]), ("Login refused", PRIVATE))
        self.assertIn("hunter2", logs.entries()[-1].message)

    async def test_logs_from_when_only_totals_were_sent_stay_private(self):
        logs = LogBook()
        logger = logging.Logger("socks4mybox.server")
        logger.addHandler(logs)
        everything = Settings(control_center_host="127.0.0.1")
        self.proxy.configure(everything.changed({"control_center_report": "totals"}))
        Agent(self.proxy, str(self.keys), logs=logs)
        logger.info("connected to 'during.example'", extra={"user": "alice"})
        self.proxy.configure(everything)
        # As after a restart.
        restored = LogBook()
        restored.restore(logs.entries())
        reporting = Agent(self.proxy, str(self.keys), logs=restored)
        logger.removeHandler(logs)
        logger.addHandler(restored)
        logger.info("connected to 'after.example'", extra={"user": "alice"})
        during, after = (await reporting.report())["logs"]
        self.assertEqual((during["user"], during["message"]), (None, PRIVATE))
        self.assertEqual((after["user"], after["message"]), ("alice", "connected to 'after.example'"))

    async def test_the_logs_name_the_user(self):
        logs = LogBook()
        logger = logging.getLogger("socks4mybox.server")
        logger.addHandler(logs)
        self.addCleanup(logger.removeHandler, logs)
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.INFO)
        self.proxy = await self.start_proxy(users={"alice": "s3cret-pw"})
        port = await self.start_echo()
        for allowed in (False, True):
            self.proxy.configure(Settings(allow_private=allowed))
            stream, _ = await self.socks_login(self.proxy, "alice", "s3cret-pw")
            await self.exchange(stream, ipv4_request(port), 10)
        named = [(e.event, e.user) for e in logs.entries() if e.user]
        self.assertEqual(named, [("Request failed", "alice"), ("Connection opened", "alice")])

    async def test_only_totals(self):
        database = Database(str(self.folder / "proxy.db"))
        self.addCleanup(database.close)
        database.record(day_of(time.time()), {"alice": Usage(1, 2, 3)}, None)
        joined = self.agent(self.center.add_box("box-1"), database)
        everything = self.proxy.settings
        self.proxy._add(Event("failed", "192.0.2.1", "alice", "before.example:443"))
        self.proxy.configure(everything.changed({"control_center_report": "totals"}))
        await joined._report(self.address)
        ((_, report),) = self.center.reports
        self.assertEqual(
            sorted(report),
            [
                "done", "local", "machine", "needs_login", "open", "opened", "orders",
                "received", "report", "sent", "started", "system", "user_count", "version",
            ],
        )  # fmt: skip
        self.assertEqual((report["report"], report["user_count"]), ("totals", 1))
        self.proxy._add(Event("failed", "192.0.2.1", "alice", "during.example:443"))
        self.proxy.configure(everything)
        self.proxy._add(Event("failed", "192.0.2.1", "alice", "after.example:443"))
        await joined._report(self.address)
        self.assertEqual(self.targets(-1), [(3, "after.example:443")])
        self.assertEqual(len(self.center.reports[-1][1]["traffic"]), 1)

    async def test_events_of_a_failed_report_come_again(self):
        joined = await self.join()
        self.proxy._add(Event("failed", "192.0.2.1", target="a"))
        self.center.removed.add("box-1")
        with self.assertRaises(center.Refused):
            await joined._report(self.address)
        self.center.removed.clear()
        self.proxy._add(Event("failed", "192.0.2.1", target="b"))
        await joined._report(self.address)
        await joined._report(self.address)
        self.assertEqual(self.targets(-2), [(1, "a"), (2, "b")])
        self.assertEqual(self.targets(-1), [])

    def targets(self, report):
        events = self.center.reports[report][1]["events"]
        return [(event["id"], event["target"]) for event in events]

    async def test_many_events_take_several_reports_and_have_a_limit(self):
        with (
            mock.patch.object(report, "EVENTS_PER_REPORT", 2),
            mock.patch.object(report, "EVENTS_WAITING", 5),
        ):
            joined = await self.join()
            for number in range(1, 8):
                self.proxy._add(Event("failed", "192.0.2.1", target=str(number)))
            await joined._report(self.address)
        got = [self.targets(report) for report in range(1, len(self.center.reports))]
        self.assertEqual(got, [[(3, "3"), (4, "4")], [(5, "5"), (6, "6")], [(7, "7")]])
        self.assertEqual(self.center.reports[-1][1]["dropped"], 2)

    async def test_nothing_is_kept_without_a_control_center(self):
        idle = self.agent()
        self.proxy.configure(Settings())
        self.proxy._add(Event("failed", "192.0.2.1"))
        self.assertFalse(idle._reports._waiting)

    async def test_traffic_by_day_and_user(self):
        database = Database(str(self.folder / "proxy.db"))
        self.addCleanup(database.close)
        now = time.time()
        old, yesterday, today = (day_of(now - days * DAY) for days in (40, 1, 0))
        for day in (old, yesterday, today):
            database.record(day, {"alice": Usage(1, 2, 3), None: Usage(4, 5, 6)}, None)
        joined = self.agent(self.center.add_box("box-1"), database)
        await joined._report(self.address)
        await joined._report(self.address)
        first, second = (report["traffic"] for _, report in self.center.reports)
        self.assertEqual([row["day"] for row in first], [today] * 2 + [yesterday] * 2)
        self.assertEqual([row["user"] for row in second], [None, "alice"])
        self.assertEqual(
            second[1],
            {"day": today, "user": "alice", "opened": 1, "sent": 2, "received": 3},
        )

    async def test_a_last_report_when_the_proxy_stops(self):
        joined = await self.join()
        self.proxy.configure(
            Settings(control_center_host=self.address[0], control_center_port=self.address[1])
        )
        self.proxy._add(Event("closed", "192.0.2.1", target="last"))
        await joined.finish()
        self.assertEqual(self.targets(-1), [(1, "last")])
        self.center.stop()
        with self.assertLogs(agent.log, "WARNING"):
            await joined.finish()  # does not raise

    async def test_only_the_owner_can_read_the_key(self):
        await self.join()
        self.assertEqual(self.files(), ["box.pem", "ca.pem"])
        for path in (*self.keys.glob("*"), *self.keys.glob("*/*")):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o077, 0, path)

    async def test_after_a_restart_it_does_not_join_again(self):
        code = self.center.add_box("box-1")
        for text in (code, code, ""):  # the code may stay in .env, or be deleted
            await self.agent(text)._report(self.address)
        self.assertEqual(self.center.asked.count("/v1/join"), 1)
        self.assertEqual(len(self.center.reports), 3)

    async def test_another_code_makes_it_another_box(self):
        await self.join()
        await self.agent(self.center.add_box("box-2"))._report(self.address)
        self.assertEqual([box for box, _ in self.center.reports], ["box-1", "box-2"])
        self.assertEqual(self.files(), ["box.pem", "ca.pem"])

    async def test_a_code_works_for_one_box_only(self):
        code = self.center.add_box("box-1")
        await self.agent(code)._report(self.address)
        shutil.rmtree(self.keys)  # a second box, with the same image and code
        with self.assertRaisesRegex(center.Refused, "refused /v1/join with status 403"):
            await self.agent(code)._report(self.address)

    async def test_whoever_is_in_between_cannot_use_the_code(self):
        code, seen = self.center.add_box("box-1"), []
        answer = self.center._answer

        def watch(method, path, box, body):
            seen.append(body.decode())
            return answer(method, path, box, body)

        with mock.patch.object(self.center, "_answer", watch):
            await self.agent(code)._report(self.address)
        joining = JoinCode.parse(code)
        self.assertNotIn(joining.secret, "".join(seen))
        self.assertNotIn(joining.secret.removeprefix("box-1-"), "".join(seen))
        # What they saw is good for the box's own key only.
        (sent,) = (json.loads(body) for body in seen if "proof" in body)
        self.assertNotEqual(joining.prove(NewKey.make().request), sent["proof"])

    async def test_a_code_from_an_older_control_center(self):
        # The last one has the name of the box already, but nobody there to check the proof.
        for secret in ("d" * 43, "box-1-" + "d" * 43):
            code = f"s4mb1-{self.center.authority.fingerprint}-{secret}"
            with self.assertRaisesRegex(IdentityError, "update that first"):
                await self.agent(code)._report(self.address)
        self.assertNotIn("/v1/join", self.center.asked)
        # But one that has joined with such a code goes on, also with the code in .env.
        new = self.center.add_box("box-1")
        await self.agent(new)._report(self.address)
        await self.agent(new.replace("s4mb2", "s4mb1"))._report(self.address)
        self.assertEqual(self.center.asked.count("/v1/join"), 1)

    async def test_joining_goes_on_after_a_lost_answer(self):
        joining = self.agent(self.center.add_box("box-1"))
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
        code = self.center.add_box("box-1")
        impostor = await self.start_center("impostor")
        with self.assertRaisesRegex(IdentityError, "nothing was sent"):
            await self.agent(code)._report(("127.0.0.1", impostor.port))
        self.assertEqual(impostor.asked, ["/v1/ca"])
        self.assertFalse(self.keys.exists())

    async def test_an_impostor_with_the_real_authority_gets_no_secret(self):
        # What /v1/ca answers is no secret, so an impostor can pass it on.
        code = self.center.add_box("box-1")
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
        with self.assertRaisesRegex(center.Refused, "401"):
            await center.ask(self.address, tls, "POST", "/v1/report", {})
        self.assertEqual(self.center.reports, [])

    async def test_a_certificate_from_another_authority_is_refused(self):
        await self.join()
        (box,) = self.keys.glob("*/box.pem")
        other = Authority(self.folder / "other")
        key = NewKey.make()
        box.write_text(
            key.private + other.sign(key.request, "box-1", "extendedKeyUsage=clientAuth\n")
        )
        with self.assertRaisesRegex(center.Refused, "hung up"):
            await self.agent()._report(self.address)
        self.assertEqual(len(self.center.reports), 1)

    async def test_a_removed_box_is_refused(self):
        joined = await self.join()
        self.center.removed.add("box-1")
        with self.assertRaisesRegex(center.Refused, "403"):
            await joined._report(self.address)

    async def test_a_certificate_is_renewed_in_time_with_a_new_key(self):
        self.center.lifetime = {"begins": -3 * DAY, "ends": DAY}
        code = self.center.add_box("box-1")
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

    async def test_it_follows_the_address_in_the_settings(self):
        with mock.patch.object(agent, "NOTICE_SECONDS", 0.02):
            following = self.agent(self.center.add_box("box-1"))
            self.proxy.configure(Settings())
            task = await self.run_agent(following)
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
        code = self.center.add_box("box-1")
        running = self.agent(code)
        self.proxy.configure(
            Settings(control_center_host=self.address[0], control_center_port=self.address[1])
        )
        errors = [
            OSError("no route"), TimeoutError(), IdentityError("bad"), RuntimeError("bug"),
        ]  # fmt: skip
        real = center.ask

        async def ask(*arguments):
            if errors:
                raise errors.pop(0)
            return await real(*arguments)

        with (
            mock.patch.object(center, "ask", ask),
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
                       "HTTP/1.0 200 -\r\n\r\n" + "x" * center.MAX_ANSWER):  # fmt: skip

            async def serve(reader, writer):
                await reader.readuntil(b"\r\n\r\n")
                writer.write(answer.encode())
                writer.close()

            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.center.certificate)
            server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=context)
            self.addCleanup(server.close)
            address = server.sockets[0].getsockname()[:2]
            with self.subTest(answer[:20]), self.assertRaises(center.Refused):
                await center.ask(address, tls, "GET", "/v1/ca")
        for body in ("", "[]", "{}", '{"certificate": 1}', "[" * 60000):
            with self.subTest(body[:20]), self.assertRaises(center.Refused):
                center.certificate_in(body.encode())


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
