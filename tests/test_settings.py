import contextlib
import os
import sqlite3
import tempfile
import unittest

from socks4mybox.control import ControlServer
from socks4mybox.database import Database
from socks4mybox.settings import MOST_BLOCKED_NETWORKS, Settings
from tests import test_control
from tests.test_control import PASSWORD
from tests.test_server import ServerTestCase, ipv4_request

NEW_PASSWORD = "a much better one"


class SettingsTests(unittest.TestCase):
    def test_what_they_can_be(self):
        settings = Settings().changed(
            {
                "private_network": "allow",
                "block_networks": [" 9.9.9.9/24 ", "", "9.9.9.0/24", "2606:4700::1"],
                "udp_address": "[2001:db8::1]",
                "connections_per_user": 5,
            }
        )
        data = settings.to_json()
        self.assertEqual(data["private_network"], "allow")
        self.assertEqual(data["block_networks"], ["9.9.9.0/24", "2606:4700::1"])
        self.assertEqual(data["udp_address"], "2001:db8::1")
        self.assertEqual(Settings().changed(data), settings)

    def test_what_they_cannot_be(self):
        for name, value in (
            ("private_network", "yes"),
            ("private_network", True),
            ("block_networks", "9.9.9.9"),
            ("block_networks", ["example.com"]),
            ("block_networks", [9]),
            ("block_networks", [f"9.9.9.{n}" for n in range(MOST_BLOCKED_NETWORKS + 1)]),
            ("udp_address", "example.com"),
            ("connections_per_user", 0),
            ("connections_per_user", True),
            ("connections_per_user", "5"),
            ("connections_in_total", 751),
            ("connections_in_total", 499),
            ("port", 1),
        ):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                Settings().changed({name: value})


class SettingsApiTests(ServerTestCase):
    asyncSetUp = test_control.ControlTests.asyncSetUp
    raw = test_control.ControlTests.raw
    call = test_control.ControlTests.call
    log_in = test_control.ControlTests.log_in
    socks_login = test_control.ControlTests.socks_login
    try_password = test_control.ControlTests.try_password

    async def save(self, **changes):
        status, _, answer = await self.call("settings/save", changes)
        self.assertEqual(status, 200, answer)
        return answer["settings"]

    async def restart(self, password=PASSWORD, **defaults):
        """Start again with the same database; return the proxy and its API."""
        database = Database(self.path)
        self.addCleanup(database.close)
        proxy = await self.start_proxy(users=database.users(), **defaults)
        return proxy, ControlServer(proxy, database, password)

    async def test_they_count_at_once(self):
        await self.log_in()
        port = await self.start_echo()

        async def reply():
            stream, _ = await self.socks_login("alice", "s3cret")
            return (await self.exchange(stream, ipv4_request(port), 10))[1]

        self.assertEqual(await reply(), 0)
        await self.save(private_network="block")
        self.assertEqual(await reply(), 2)
        await self.save(private_network="allow", block_networks=["127.0.0.0/8"])
        self.assertEqual(await reply(), 2)
        # The first connection is still open.
        await self.save(block_networks=[], connections_per_user=1)
        self.assertEqual(await reply(), 1)
        await self.save(connections_per_user=2)
        self.assertEqual(await reply(), 0)

    async def test_wrong_ones_change_nothing(self):
        await self.log_in()
        before = self.proxy.settings
        status, _, answer = await self.call(
            "settings/save", {"connections_per_user": 5, "block_networks": ["router"]}
        )
        self.assertEqual(status, 400)
        self.assertEqual(answer["error"], "“router” is not an IP address or network.")
        self.database._db.execute("PRAGMA query_only = ON")
        with self.assertLogs("socks4mybox.control", "ERROR"):
            status, _, _ = await self.call("settings/save", {"connections_per_user": 5})
        self.assertEqual(status, 500)
        self.assertIs(self.proxy.settings, before)

    async def test_they_survive_a_restart(self):
        await self.log_in()
        await self.save(private_network="block", connections_per_user=7)
        proxy, _ = await self.restart()
        self.assertEqual(proxy.settings, self.proxy.settings)
        self.assertEqual(
            proxy.settings, Settings(allow_private=False, connections_per_user=7)
        )

    async def test_a_later_change_outside_the_web_ui_counts(self):
        await self.log_in()
        await self.save(private_network="block", udp_address="192.0.2.1")
        proxy, _ = await self.restart(udp_address="192.0.2.2")
        self.assertEqual(
            proxy.settings, Settings(allow_private=False, udp_address="192.0.2.2")
        )
        # For good: going back to the first one does not bring the change back.
        proxy, _ = await self.restart()
        self.assertIsNone(proxy.settings.udp_address)

    async def test_back_to_defaults(self):
        await self.log_in()
        await self.save(private_network="block", connections_per_user=7)
        _, _, answer = await self.call("settings")
        self.assertNotEqual(answer["settings"], answer["defaults"])
        self.assertEqual(await self.save(**answer["defaults"]), answer["defaults"])
        self.assertEqual(self.database.settings(), {})

    async def test_no_udp_address_means_the_one_it_started_with(self):
        proxy, control = await self.restart(udp_address="192.0.2.7")
        control._save_settings({"udp_address": "192.0.2.8"})
        control._save_settings({"udp_address": ""})
        self.assertEqual(proxy.settings.udp_address, "192.0.2.7")

    async def test_limits_that_no_longer_go_together_are_dropped(self):
        await self.log_in()
        await self.save(connections_per_user=600)
        with self.assertLogs("socks4mybox.control", "WARNING"):
            proxy, _ = await self.restart(connections_in_total=550)
        self.assertEqual(proxy.settings.connections_per_user, 500)

    async def test_new_password(self):
        await self.log_in()
        other = self.cookie
        await self.log_in()
        change = {"current": PASSWORD, "new": NEW_PASSWORD}
        self.assertEqual((await self.call("password", change))[0], 200)
        self.assertEqual((await self.call("state"))[0], 200)
        self.cookie = other
        self.assertEqual((await self.call("state"))[0], 401)
        self.assertEqual((await self.try_password(PASSWORD))[0], 403)
        self.assertEqual((await self.try_password(NEW_PASSWORD))[0], 200)
        with open(self.path, "rb") as file:
            content = file.read()
        self.assertNotIn(PASSWORD.encode(), content)
        self.assertNotIn(NEW_PASSWORD.encode(), content)

    async def test_new_password_after_a_restart(self):
        await self.log_in()
        await self.call("password", {"current": PASSWORD, "new": NEW_PASSWORD})
        _, control = await self.restart()
        for _ in range(2):  # the slow way, then the fast one
            for password, right in ((PASSWORD, False), (NEW_PASSWORD, True)):
                with self.subTest(password=password):
                    try:
                        await control._log_in({"password": password}, {})
                    except Exception:
                        self.assertFalse(right)
                    else:
                        self.assertTrue(right)
        # How to get back in after forgetting it.
        _, control = await self.restart("another in .env")
        await control._log_in({"password": "another in .env"}, {})
        _, control = await self.restart()
        await control._log_in({"password": PASSWORD}, {})

    async def test_password_needs_the_current_one_and_guesses_are_limited(self):
        await self.log_in()
        for current, new, expected in (
            ("wrong", NEW_PASSWORD, 403),
            (PASSWORD, "too short", 400),
            (PASSWORD, "x" * 1001, 400),
            (PASSWORD, "with a\nnew line", 400),
            (PASSWORD, "\ud800" * 12, 400),
        ):
            with self.subTest(current=current, new=new):
                answer = await self.call("password", {"current": current, "new": new})
                self.assertEqual(answer[0], expected)
        for _ in range(9):
            await self.call("password", {"current": "wrong", "new": NEW_PASSWORD})
        answer = await self.call("password", {"current": PASSWORD, "new": NEW_PASSWORD})
        self.assertEqual(answer[0], 429)


class UpgradeTests(ServerTestCase):
    async def test_a_database_of_version_1_keeps_its_users(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "proxy.db")
            Database(path, lambda: {"alice": "s3cret"}).close()
            with contextlib.closing(sqlite3.connect(path)) as old:
                old.execute("DROP TABLE settings")
                old.execute("PRAGMA user_version = 1")
            with contextlib.closing(Database(path, lambda: self.fail("not new"))) as new:
                self.assertEqual(list(new.users()), ["alice"])
                self.assertEqual(new.settings(), {})
                new.save_settings({"a": ("1", "2")})
            with contextlib.closing(Database(path)) as again:
                self.assertEqual(again.settings(), {"a": ("1", "2")})
