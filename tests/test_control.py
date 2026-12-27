"""The web UI's API over a real Unix socket, in front of a real proxy."""

import asyncio
import json
import logging
import os
import sqlite3
import stat
import tempfile
from unittest import mock

from socks4mybox import public_address, recorder
from socks4mybox.control import ControlServer
from socks4mybox.public_address import PublicAddress
from socks4mybox.database import Database
from socks4mybox.limits import LoginThrottle
from socks4mybox.logs import LogBook
from socks4mybox.passwords import Secret
from socks4mybox.records import Usage
from socks4mybox.users import check_user
from tests.test_public_address import answering
from tests.test_server import NO_AUTH_HELLO, ServerTestCase, free_port, ipv4_request

PASSWORD = "ui password ž"


class ControlTestCase(ServerTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "proxy.db")
        self.socket = os.path.join(folder.name, "control.sock")
        self.database = Database(self.path, lambda: {"alice": "s3cret"})
        self.addCleanup(self.database.close)
        self.proxy = await self.start_proxy(users=self.database.users())
        # Names that no lookup can resolve, so that nothing here asks the
        # internet unless the test says what the services answer.
        self.control = ControlServer(
            self.proxy,
            self.database,
            PASSWORD,
            public_address=PublicAddress(("https://one", "https://two")),
        )
        await self.control.start(self.socket)
        self.addAsyncCleanup(self.control.close)
        self.cookie = ""

    async def raw(self, request):
        reader, writer = await asyncio.open_unix_connection(self.socket)
        writer.write(request)
        async with asyncio.timeout(5):
            response = await reader.read()
        writer.close()
        head, _, body = response.partition(b"\r\n\r\n")
        return int(head.split()[1]), head.decode(), json.loads(body)

    async def call(
        self,
        path,
        data=None,
        content_type="application/json",
        scheme="http",
        visitor="",
    ):
        body = b"" if data is None else json.dumps(data).encode()
        method = "GET" if data is None else "POST"
        return await self.raw(
            f"{method} /api/{path} HTTP/1.0\r\nCookie: {self.cookie}\r\n"
            f"X-Forwarded-Proto: {scheme}\r\nX-Real-IP: {visitor}\r\n"
            f"Content-Type: {content_type}\r\nContent-Length: {len(body)}\r\n\r\n".encode()
            + body
        )

    async def log_in(self):
        status, head, _ = await self.call("login", {"password": PASSWORD})
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly; SameSite=Strict", head)
        self.cookie = head.split("Set-Cookie: ")[1].split(";")[0]

    async def state(self):
        status, _, state = await self.call("state")
        self.assertEqual(status, 200)
        return state

    async def open_connection(self, port):
        stream, accepted = await self.socks_login(self.proxy, "alice", "s3cret")
        self.assertTrue(accepted)
        reply = await self.exchange(stream, ipv4_request(port), 10)
        self.assertEqual(reply[1], 0)
        return stream

    async def try_password(self, password, visitor="192.0.2.1"):
        return await self.call("login", {"password": password}, visitor=visitor)


class ControlTests(ControlTestCase):
    async def test_everything_but_health_needs_a_login(self):
        self.assertEqual((await self.call("health"))[0], 200)
        self.assertEqual((await self.call("state"))[0], 401)
        self.assertEqual((await self.call("settings"))[0], 401)
        self.assertEqual((await self.call("logs"))[0], 401)
        self.assertEqual((await self.call("export/logs"))[0], 401)
        for path in (
            "logout",
            "users/save",
            "users/remove",
            "users/days",
            "connections/close",
            "settings/save",
            "password",
            "restart",
            "restart/cancel",
        ):
            with self.subTest(path=path):
                self.assertEqual((await self.call(path, {}))[0], 401)
        self.cookie = "socks4mybox=guess"
        self.assertEqual((await self.call("state"))[0], 401)

    async def test_logs_show_what_was_done_and_outlast_a_restart(self):
        logger = logging.getLogger("socks4mybox")
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.INFO)
        book = self.control._logs
        logger.addHandler(book)
        self.addCleanup(logger.removeHandler, book)
        await self.try_password("wr0ng-password")
        await self.log_in()
        await self.call("users/save", {"name": "bob", "password": "b0b-secret-pass"})
        await self.call("users/remove", {"name": "bob"})
        logger.removeHandler(book)

        status, _, answer = await self.call("logs")
        self.assertEqual(status, 200)
        self.assertEqual(
            [(e["severity"], e["event"], e["user"], e["message"]) for e in answer["logs"]],
            [
                ("info", "Users changed", "bob", "web UI: removed user 'bob'"),
                ("info", "Users changed", "bob", "web UI: added user 'bob'"),
                ("info", "Web UI login", None, "web UI: login from ''"),
                ("warning", "Web UI login", None, "web UI: wrong password from '192.0.2.1'"),
            ],
        )
        self.assertNotIn("wr0ng-password", json.dumps(answer))
        self.assertNotIn("b0b-secret-pass", json.dumps(answer))

        await self.control.save()
        await self.control.save()  # nothing twice
        later = LogBook()
        later.handle(logging.makeLogRecord({"msg": "listening", "levelno": logging.INFO}))
        ControlServer(self.proxy, self.database, PASSWORD, logs=later)
        self.assertEqual(
            [entry.message for entry in later.entries()],
            [*(e["message"] for e in reversed(answer["logs"])), "listening"],
        )

    async def test_wrong_password(self):
        for password in ("", "wrong", "\ud800"):
            with self.subTest(password=password):
                status, head, _ = await self.call("login", {"password": password})
                self.assertEqual(status, 403)
                self.assertNotIn("Set-Cookie", head)

    async def test_guessing_is_limited_but_not_for_browsers_that_logged_in(self):
        _, head, _ = await self.try_password(PASSWORD)
        cookies = [line for line in head.split("\r\n") if line.startswith("Set-Cookie")]
        self.assertEqual(len(cookies), 2)
        for _ in range(10):
            self.assertEqual((await self.try_password("wrong"))[0], 403)
        self.assertEqual((await self.try_password(PASSWORD))[0], 429)
        self.assertEqual((await self.try_password(PASSWORD, "192.0.2.2"))[0], 200)

        self.cookie = "; ".join(c.split(": ")[1].split(";")[0] for c in cookies)
        self.assertEqual((await self.try_password(PASSWORD))[0], 200)
        # Neither a made-up cookie nor a real one allows endless guesses.
        for _ in range(10):
            self.assertEqual((await self.try_password("wrong"))[0], 403)
        self.assertEqual((await self.try_password(PASSWORD))[0], 429)
        self.cookie = "socks4mybox-known=guess"
        self.assertEqual((await self.try_password(PASSWORD))[0], 429)

    async def test_made_up_addresses_do_not_allow_endless_guesses(self):
        _, head, _ = await self.try_password(PASSWORD)
        known = head.split("Set-Cookie: ")[2].split(";")[0]
        codes = [
            (await self.try_password("wrong", f"192.0.2.{number}"))[0]
            for number in range(110)
        ]
        self.assertEqual((codes.count(403), codes.count(429)), (100, 10))
        self.cookie = known
        self.assertEqual((await self.try_password(PASSWORD))[0], 200)

    async def test_a_strong_password_works_while_others_guess(self):
        self.control._sessions.password = Secret(password="Vr3xkQ9ztLm2yBw8nHc5")
        for _ in range(12):
            await self.try_password("wrong")
        self.assertEqual((await self.try_password("wrong"))[0], 429)
        self.assertEqual((await self.try_password("Vr3xkQ9ztLm2yBw8nHc5"))[0], 200)

    async def test_long_guesses_are_limited_too(self):
        codes = [
            (await self.try_password(f"Password12345678-{number}"))[0]
            for number in range(105)
        ]
        self.assertEqual((codes.count(403), codes.count(429)), (100, 5))

    async def test_long_guesses_from_made_up_addresses_are_limited_too(self):
        self.control._sessions._wrong_in_total = LoginThrottle(2)
        codes = [
            (await self.try_password(f"Password12345678-{n}", f"192.0.2.{n}"))[0]
            for n in range(25)
        ]
        self.assertEqual((codes.count(403), codes.count(429)), (20, 5))

    async def test_changes_sent_at_once_are_made_one_after_the_other(self):
        await self.log_in()
        new = {"name": "bob", "password": "bob-password"}
        answers = await asyncio.gather(*(self.call("users/save", new) for _ in range(5)))
        self.assertEqual(sorted(status for status, _, _ in answers), [200] + [409] * 4)

    async def test_socket_is_private_unless_told_otherwise(self):
        self.assertEqual(stat.S_IMODE(os.stat(self.socket).st_mode), 0o600)
        other = ControlServer(self.proxy, self.database, PASSWORD)
        await other.start(self.socket + "2", 0o666)
        self.addAsyncCleanup(other.close)
        self.assertEqual(stat.S_IMODE(os.stat(self.socket + "2").st_mode), 0o666)

    async def test_cookie_stays_on_https(self):
        for scheme, secure in (("https", True), ("http", False)):
            with self.subTest(scheme=scheme):
                _, head, _ = await self.call(
                    "login", {"password": PASSWORD}, scheme=scheme
                )
                self.assertEqual("; Secure" in head, secure)

    async def test_logout_ends_the_session(self):
        await self.log_in()
        await self.state()
        self.assertEqual((await self.call("logout", {}))[0], 200)
        self.assertEqual((await self.call("state"))[0], 401)

    async def test_cross_site_form_posts_are_refused(self):
        await self.log_in()
        answer = await self.call("users/remove", {"name": "alice"}, "text/plain")
        self.assertEqual(answer[0], 415)
        self.assertEqual((await self.state())["users"], ["alice"])

    async def test_malformed_requests(self):
        for request, expected in (
            (b"nonsense\r\n\r\n", 400),
            (b"POST /api/login HTTP/1.1\r\nContent-Length: -1\r\n\r\n", 400),
            (b"POST /api/login HTTP/1.1\r\nContent-Length: 99999999\r\n\r\n", 413),
            (
                b"POST /api/login HTTP/1.1\r\nContent-Type: application/json\r\n"
                b"Content-Length: 2\r\n\r\n[]",
                400,
            ),
        ):
            with self.subTest(request=request):
                self.assertEqual((await self.raw(request))[0], expected)

    async def test_state_shows_traffic(self):
        await self.log_in()
        stream = await self.open_connection(await self.start_echo())
        await self.exchange(stream, b"hello", 5)
        state = await self.state()
        (connection,) = state["connections"]
        self.assertEqual(connection["user"], "alice")
        self.assertEqual((connection["sent"], connection["received"]), (5, 5))
        self.assertEqual((connection["host"], connection["ip"]), ("127.0.0.1", "127.0.0.1"))
        self.assertEqual((state["opened"], state["sent"]), (1, 5))
        self.assertNotIn("s3cret", json.dumps(state))

        stream[1].write_eof()
        await self.assert_closed(stream)
        await asyncio.sleep(0.05)
        state = await self.state()
        self.assertEqual(state["connections"], [])
        self.assertEqual((state["events"][0]["kind"], state["events"][0]["sent"]), ("closed", 5))

    async def test_failures_are_listed(self):
        await self.log_in()
        await self.socks_login(self.proxy, "alice", "wrong")
        stream, _ = await self.socks_login(self.proxy, "alice", "s3cret")
        await self.exchange(stream, ipv4_request(free_port()), 10)
        failed, wrong = (await self.state())["events"]
        self.assertEqual((failed["kind"], failed["detail"]), ("failed", "connection refused"))
        self.assertEqual((wrong["kind"], wrong["user"]), ("login", "alice"))

    async def test_the_public_address_is_looked_up_when_asked(self):
        await self.log_in()
        opener = answering("203.0.113.7", OSError("refused"))
        with mock.patch.object(
            public_address.urllib.request, "build_opener", lambda *a: opener
        ):
            status, _, found = await self.call("public-address", {})
            self.assertEqual((status, found["address"]), (200, "203.0.113.7"))
            # Kept, so a second look does not ask again.
            status, _, again = await self.call("public-address", {})
            self.assertEqual((status, again["address"]), (200, "203.0.113.7"))
            self.assertEqual((await self.state())["public_address"], "203.0.113.7")
            status, _, failed = await self.call("public-address", {"again": True})
        self.assertEqual(status, 503)
        self.assertIn("public address", failed["error"])

    async def test_the_state_looks_the_public_address_up_by_itself(self):
        await self.log_in()
        self.assertEqual((await self.state())["public_address"], "")
        opener = answering("203.0.113.9")
        with mock.patch.object(
            public_address.urllib.request, "build_opener", lambda *a: opener
        ):
            for _ in range(20):
                found = (await self.state())["public_address"]
                if found:
                    break
                await asyncio.sleep(0.05)
        self.assertEqual(found, "203.0.113.9")

    async def test_the_public_address_needs_a_login(self):
        status, _, _ = await self.call("public-address", {})
        self.assertEqual(status, 401)

    async def test_disconnect(self):
        await self.log_in()
        stream = await self.open_connection(await self.start_echo())
        (connection,) = (await self.state())["connections"]
        await self.call("connections/close", {"id": connection["id"]})
        await self.assert_closed(stream)

    async def test_added_user_works_at_once_and_is_saved(self):
        await self.log_in()
        user = {"name": "bob", "password": "a:b c d e f g"}
        self.assertEqual((await self.call("users/save", user))[0], 200)
        self.assertTrue((await self.socks_login(self.proxy, "bob", "a:b c d e f g"))[1])
        self.assertTrue(self.database.users()["bob"].matches(b"a:b c d e f g"))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        # Adding is not changing, so an existing user is safe from a typo.
        self.assertEqual((await self.call("users/save", user))[0], 409)

    async def test_new_password_ends_old_connections(self):
        await self.log_in()
        stream = await self.open_connection(await self.start_echo())
        user = {"name": "alice", "password": "new-password", "replace": True}
        self.assertEqual((await self.call("users/save", user))[0], 200)
        await self.assert_closed(stream)
        self.assertFalse((await self.socks_login(self.proxy, "alice", "s3cret"))[1])
        self.assertTrue((await self.socks_login(self.proxy, "alice", "new-password"))[1])

    async def test_removed_user_is_out(self):
        await self.log_in()
        port = await self.start_echo()
        stream = await self.open_connection(port)
        waiting, _ = await self.socks_login(self.proxy, "alice", "s3cret")
        self.assertEqual((await self.call("users/remove", {"name": "alice"}))[0], 200)
        await self.assert_closed(stream)
        # Logged in before the removal, but had not asked for anything yet.
        self.assertEqual((await self.exchange(waiting, ipv4_request(port), 10))[1], 2)
        self.assertFalse((await self.socks_login(self.proxy, "alice", "s3cret"))[1])
        self.assertEqual((await self.state())["users"], [])

    async def test_with_and_without_a_login_at_once(self):
        self.proxy.local = True
        await self.log_in()
        port = await self.start_echo()
        self.assertFalse((await self.state())["needs_login"])
        stream, code = await self.connect(self.proxy, ipv4_request(port))
        self.assertEqual(code, 0)
        # A program that offers both, as curl does, uses its login.
        both = await self.dial(self.proxy)
        self.assertEqual(await self.exchange(both, b"\x05\x02\x00\x02", 2), b"\x05\x02")
        # It does not get in with a wrong one.
        self.assertFalse((await self.socks_login(self.proxy, "alice", "bad"))[1])
        named = await self.open_connection(port)
        waiting = await self.dial(self.proxy)
        self.assertEqual(await self.exchange(waiting, NO_AUTH_HELLO, 2), b"\x05\x00")
        # Another user changes nothing for those without a login.
        user = {"name": "bob", "password": "bob-password"}
        self.assertEqual((await self.call("users/save", user))[0], 200)
        users = [connection["user"] for connection in (await self.state())["connections"]]
        self.assertEqual(sorted(users, key=str), sorted([None, "alice"], key=str))

        never = {"anonymous": "never"}
        self.assertEqual((await self.call("settings/save", never))[0], 200)
        await self.assert_closed(stream)
        # Let in before, but had not asked for anything yet.
        self.assertEqual((await self.exchange(waiting, ipv4_request(port), 10))[1], 2)
        users = [connection["user"] for connection in (await self.state())["connections"]]
        self.assertEqual(users, ["alice"])
        named[1].close()
        stream = await self.dial(self.proxy)
        self.assertEqual(await self.exchange(stream, NO_AUTH_HELLO, 2), b"\x05\xff")
        self.assertTrue((await self.socks_login(self.proxy, "bob", "bob-password"))[1])

    async def test_other_machines_need_a_login_unless_told_otherwise(self):
        await self.log_in()
        self.assertTrue((await self.state())["needs_login"])
        stream = await self.dial(self.proxy)
        self.assertEqual(await self.exchange(stream, NO_AUTH_HELLO, 2), b"\x05\xff")
        await self.call("settings/save", {"anonymous": "anyone"})
        stream = await self.dial(self.proxy)
        self.assertEqual(await self.exchange(stream, NO_AUTH_HELLO, 2), b"\x05\x00")

    async def test_without_users_a_program_with_a_login_gets_in_too(self):
        self.proxy.local = True
        self.proxy.remove_user("alice")
        both = await self.dial(self.proxy)
        self.assertEqual(await self.exchange(both, b"\x05\x02\x00\x02", 2), b"\x05\x00")

    async def test_failed_save_changes_nothing(self):
        await self.log_in()
        self.database._db.execute("PRAGMA query_only = ON")
        for path, data in (
            ("users/remove", {"name": "alice"}),
            ("users/save", {"name": "bob", "password": "bob-password"}),
        ):
            status, _, answer = await self.call(path, data)
            self.assertEqual(status, 500)
            self.assertIn("Nothing changed", answer["error"])
        self.assertEqual((await self.state())["users"], ["alice"])
        self.assertTrue((await self.socks_login(self.proxy, "alice", "s3cret"))[1])

    async def test_a_restart_keeps_users_traffic_and_events(self):
        await self.log_in()
        port = await self.start_echo()
        for _ in range(2):
            stream = await self.open_connection(port)
            await self.exchange(stream, b"hello", 5)
            stream[1].write_eof()
            await self.assert_closed(stream)
            await asyncio.sleep(0.05)
            await self.control.save()
        await self.call("users/save", {"name": "bob", "password": "bob-password"})
        before = await self.state()
        self.assertEqual(before["usage"], {"alice": {"opened": 2, "sent": 10, "received": 10}})

        database = Database(self.path, lambda: self.fail("not new"))
        self.addCleanup(database.close)
        proxy = await self.start_proxy(users=database.users())
        after = ControlServer(proxy, database, PASSWORD)._state()
        self.assertEqual(len(after["events"]), 2)
        for key in ("users", "events", "days", "usage"):
            self.assertEqual(after[key], before[key], key)

    async def test_the_days_of_one_user(self):
        await self.log_in()
        self.database.record("2026-12-23", {"alice": Usage(1, 2, 3)}, None)
        self.database.record("2026-12-24", {None: Usage(4, 5, 6)}, None)
        for name, days in (
            ("alice", [{"day": "2026-12-23", "opened": 1, "sent": 2, "received": 3}]),
            ("nobody", []),
        ):
            with self.subTest(name=name):
                status, _, answer = await self.call("users/days", {"name": name})
                self.assertEqual((status, answer), (200, {"days": days}))
        self.assertEqual((await self.call("users/days", {}))[0], 400)

    async def test_the_days_of_one_user_cannot_be_read(self):
        await self.log_in()
        error = sqlite3.OperationalError("disk I/O error")
        with (
            mock.patch.object(self.database, "user_days", side_effect=error),
            self.assertLogs("socks4mybox.control", "ERROR") as logged,
        ):
            status, _, answer = await self.call("users/days", {"name": "alice"})
        self.assertEqual(status, 500)
        self.assertIn("could not be read (disk I/O error)", answer["error"])
        self.assertNotIn("Traceback", "".join(logged.output))

    async def test_traffic_is_kept_until_it_can_be_saved(self):
        await self.open_connection(await self.start_echo())
        self.database._db.execute("PRAGMA query_only = ON")
        with self.assertLogs("socks4mybox.recorder", "ERROR"):
            await self.control.save()
        self.assertEqual(self.database.usage(), {})
        self.database._db.execute("PRAGMA query_only = OFF")
        await self.control.save()
        await self.control.save()
        self.assertEqual(self.database.usage()["alice"]["opened"], 1)

    async def test_saving_twice_at_once(self):
        # As when somebody downloads a file while the regular saving is under way.
        self.control._logs.handle(
            logging.makeLogRecord({"msg": "listening", "levelno": logging.INFO})
        )
        with self.assertNoLogs("socks4mybox.recorder", "ERROR"):
            await asyncio.gather(self.control.save(), self.control.save())
        self.assertEqual([entry.message for entry in self.database.logs()], ["listening"])

    async def test_saving_goes_on_after_the_totals_could_not_be_read(self):
        broken = mock.patch.object(
            self.database, "usage", side_effect=sqlite3.OperationalError("disk I/O error")
        )
        with mock.patch.object(recorder, "SAVE_SECONDS", 0.05):
            await self.control.close()
            await self.control.start(self.socket)
            await self.log_in()
            with broken, self.assertLogs("socks4mybox.recorder", "ERROR") as logged:
                await self.open_connection(await self.start_echo())
                # The second time, there is nothing new to save.
                async with asyncio.timeout(5):
                    while len(logged.records) < 2:
                        await asyncio.sleep(0.01)
            async with asyncio.timeout(5):
                while not (usage := (await self.state())["usage"]):
                    await asyncio.sleep(0.01)
            self.assertEqual(usage["alice"]["opened"], 1)
            await self.open_connection(await self.start_echo())
            async with asyncio.timeout(5):
                while self.database.usage()["alice"]["opened"] < 2:
                    await asyncio.sleep(0.01)

    async def test_what_a_new_login_cannot_have(self):
        good = "twelve-chars"
        check_user("a", good)
        for name, password in (
            ("", good),
            ("x", ""),
            ("x", "eleven-long"),
            ("a:b", good),
            ("#a", good),
            (" a", good),
            ("a", good + "\nroot:pw"),
            ("a", good + "\ry"),
            ("a", good + "\ud800"),
            ("ž" * 128, good),
        ):
            with self.subTest(name=name, password=password), self.assertRaises(ValueError):
                check_user(name, password)
