"""What a control center can change on a box, and what it cannot."""

import asyncio
import tempfile
from unittest import mock

from socks4mybox import agent
from socks4mybox.agent import Agent
from socks4mybox.control import ControlServer
from socks4mybox.database import Database
from socks4mybox.orders import Orders
from socks4mybox.passwords import hash_password
from socks4mybox.settings import Settings
from tests.test_agent import AgentTestCase
from tests.test_server import ServerTestCase, ipv4_request

ALLOWED = Settings(
    allow_private=True, control_center_host="127.0.0.1", control_center_orders="allow"
)


class OrdersTests(ServerTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Database(f"{folder.name}/proxy.db")
        self.addCleanup(self.database.close)
        self.database.save_user("alice", "s3cret")
        self.proxy = await self.start_proxy(users=self.database.users())
        self.control = ControlServer(self.proxy, self.database, "ui-password")
        self.proxy.configure(ALLOWED)
        self.orders = Orders(self.proxy, self.control)

    async def order(self, action, **values):
        return await self.orders.carry_out({"id": 1, "action": action} | values)

    async def can_log_in(self, name, password):
        (_, writer), accepted = await self.socks_login(self.proxy, name, password)
        writer.close()
        return accepted

    async def test_users(self):
        for action, name, word in (("add_user", "bob", "one"), ("change_password", "bob", "two")):
            with self.assertLogs("socks4mybox") as logs:
                self.assertEqual(await self.order(action, user=name, hash=hash_password(word)), "")
            self.assertNotIn("scrypt", str(logs.output))
            self.assertTrue(await self.can_log_in(name, word))
        self.assertFalse(await self.can_log_in("bob", "one"))
        self.assertTrue(self.database.users()["bob"].matches(b"two"))
        self.assertEqual(await self.order("remove_user", user="bob"), "")
        self.assertFalse(await self.can_log_in("bob", "two"))
        self.assertEqual(list(self.database.users()), ["alice"])

    async def test_what_does_not_fit_is_refused_with_a_reason(self):
        good = hash_password("x")
        for values, reason in (
            ({"action": "add_user", "user": "alice", "hash": good}, "already a user"),
            ({"action": "change_password", "user": "bob", "hash": good}, "no user"),
            ({"action": "remove_user", "user": "bob"}, "no user"),
            ({"action": "add_user", "user": "a:b", "hash": good}, "cannot contain"),
            ({"action": "add_user", "user": "", "hash": good}, "username"),
            ({"action": "add_user", "user": "\ud800", "hash": good}, "control characters"),
            ({"action": "add_user", "user": "a\nb", "hash": good}, "control characters"),
            ({"action": "add_user", "user": "ä" * 128, "hash": good}, "255 bytes"),
            ({"action": "add_user", "user": "bob", "hash": "plain"}, "hash"),
            # So slow or so big that every login would stop the box.
            ({"action": "add_user", "user": "bob", "hash": good.replace("16384", "1048576")}, "hash"),
            ({"action": "add_user", "user": "bob", "hash": good + "\n"}, "hash"),
            ({"action": "add_user", "user": "bob"}, "does not know"),
            ({"action": "remove_user", "user": ["alice"]}, "does not know"),
            ({"action": "save_settings", "settings": {"anonymous": "anyone"}}, "does not know"),
            ({"action": "run", "command": "id"}, "does not know"),
            ({}, "does not know"),
        ):  # fmt: skip
            with self.subTest(values):
                self.assertIn(reason, await self.orders.carry_out(values))
        self.assertEqual(list(self.database.users()), ["alice"])

    async def test_disconnect(self):
        port = await self.start_echo()
        stream, _ = await self.socks_login(self.proxy, "alice", "s3cret")
        await self.exchange(stream, ipv4_request(port), 10)
        ((number, _),) = self.proxy.connections.items()
        started = int(self.proxy.started)
        # The same number from before a restart is another connection.
        gone = await self.order("disconnect", connection=number, started=started - 1)
        self.assertIn("ended already", gone)
        self.assertEqual(len(self.proxy.connections), 1)
        self.assertEqual(
            await self.order("disconnect", connection=number, started=started), ""
        )
        await self.assert_closed(stream)
        self.assertIn(
            "ended already", await self.order("disconnect", connection=number, started=started)
        )

    async def test_nothing_unless_allowed_on_the_box(self):
        self.proxy.configure(Settings())
        self.assertIn("not allow", await self.order("remove_user", user="alice"))
        self.assertEqual(list(self.database.users()), ["alice"])

    async def test_users_in_a_file_stay(self):
        orders = Orders(self.proxy)
        self.assertIn("in a file", await orders.carry_out({"action": "remove_user", "user": "alice"}))


class AskingTests(AgentTestCase):
    """The agent asks for orders, over a real connection."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Database(f"{folder.name}/proxy.db")
        self.addCleanup(self.database.close)
        self.database.save_user("alice", "s3cret")
        self.proxy = await self.start_proxy(users=self.database.users())
        control = ControlServer(self.proxy, self.database, "ui-password")
        self.joined = Agent(
            self.proxy,
            str(self.keys),
            self.center.add_box("home"),
            self.database,
            Orders(self.proxy, control),
        )

    async def start(self, orders):
        self.proxy.configure(
            Settings(
                control_center_host="127.0.0.1",
                control_center_port=self.center.port,
                control_center_orders=orders,
            )
        )
        running = asyncio.create_task(self.joined.run())
        self.addCleanup(running.cancel)
        await self.until(lambda: self.center.reports)

    async def test_what_came_of_an_order_is_reported_at_once(self):
        await self.start("allow")
        with mock.patch.object(agent, "ASK_SECONDS", 0.05):
            await self.until(lambda: "/v1/orders" in self.center.asked)
            self.center.orders = [
                {"id": 7, "action": "remove_user", "user": "alice"},
                {"id": 8, "action": "remove_user", "user": "alice"},
            ]
            await self.until(lambda: len(self.center.reports) == 2)
            report = self.center.reports[1][1]
            self.assertEqual(report["users"], [])
            self.assertEqual(report["orders"], "allow")
            self.assertEqual(
                report["done"],
                [{"id": 7, "error": ""}, {"id": 8, "error": "There is no user “alice”."}],
            )
            # Said once only.
            self.center.orders = [{"id": 9, "action": "nothing"}]
            await self.until(lambda: len(self.center.reports) == 3)
            self.assertEqual([done["id"] for done in self.center.reports[2][1]["done"]], [9])

    async def test_it_does_not_even_ask_unless_allowed(self):
        self.center.orders = [{"id": 7, "action": "remove_user", "user": "alice"}]
        with mock.patch.object(agent, "NOTICE_SECONDS", 0.01):
            await self.start("refuse")
            await asyncio.sleep(0.2)
            self.assertNotIn("/v1/orders", self.center.asked)
            # Changing that on the box is noticed soon.
            self.proxy.configure(self.proxy.settings.changed({"control_center_orders": "allow"}))
            await self.until(lambda: not self.proxy.user_names)

    async def test_a_control_center_without_orders_still_gets_reports(self):
        answer = self.center._answer

        def older(method, path, box, body):
            return (404, "") if path == "/v1/orders" else answer(method, path, box, body)

        with (
            mock.patch.object(self.center, "_answer", older),
            mock.patch.object(agent, "NOTICE_SECONDS", 0.01),
            mock.patch.object(agent, "REPORT_SECONDS", 0.2),
            self.assertLogs("socks4mybox.agent") as logs,
        ):
            await self.start("allow")
            await self.until(lambda: len(self.center.reports) >= 4)
        self.assertEqual(sum("no orders" in line for line in logs.output), 1)

    async def test_nonsense_does_not_stop_the_reports(self):
        with (
            mock.patch.object(agent, "NOTICE_SECONDS", 0.01),
            mock.patch.object(agent, "ASK_SECONDS", 0.01),
            mock.patch.object(agent, "REPORT_SECONDS", 0.1),
        ):
            await self.start("allow")
            for nonsense in ("orders", [1], [{"action": "remove_user", "user": "alice"}], None):
                before = len(self.center.reports)
                self.center.orders = nonsense
                await self.until(lambda: len(self.center.reports) > before + 1)
        self.assertEqual(self.proxy.user_names, {"alice"})

