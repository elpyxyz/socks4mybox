"""What a control center can change on a box, and what it cannot."""

import asyncio
import os
import tempfile
import time
from unittest import mock

from socks4mybox import agent
from socks4mybox.agent import Agent
from socks4mybox.control import ControlServer
from socks4mybox.database import Database
from socks4mybox.identity import IdentityError, NewKey
from socks4mybox.orders import Orders
from socks4mybox.passwords import hash_password
from socks4mybox.settings import Settings
from tests.control_center import DAY, Authority, openssl, sign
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
        self.orders = Orders(self.proxy, self.control.accounts)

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
            self.center.add_box("box-1"),
            self.database,
            Orders(self.proxy, control.accounts),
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
                self.center.order(7, action="remove_user", user="alice"),
                self.center.order(8, action="remove_user", user="alice"),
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
            self.center.orders = [self.center.order(9, action="nothing")]
            await self.until(lambda: len(self.center.reports) == 3)
            self.assertEqual([done["id"] for done in self.center.reports[2][1]["done"]], [9])

    async def test_an_order_without_a_signature_is_refused(self):
        await self.start("allow")
        with (
            mock.patch.object(agent, "ASK_SECONDS", 0.05),
            self.assertLogs("socks4mybox.agent", "WARNING"),
        ):
            # Whoever took over the way in could add an order, or change a signed one.
            changed = self.center.order(8, action="nothing") | {
                "action": "remove_user",
                "user": "alice",
            }
            self.center.orders = [{"id": 7, "action": "remove_user", "user": "alice"}, changed]
            await self.until(lambda: len(self.center.reports) == 2)
        done = self.center.reports[1][1]["done"]
        self.assertIn("only signed orders", done[0]["error"])
        self.assertEqual([one["id"] for one in done], [7, 8])
        self.assertEqual(self.proxy.user_names, {"alice"})

    async def test_it_does_not_even_ask_unless_allowed(self):
        self.center.orders = [self.center.order(7, action="remove_user", user="alice")]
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


class SignatureTests(AgentTestCase):
    """Which orders the box believes to be from the control center."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.identity = (await self.join())._identity
        self.authority = self.center.authority

    def refused(self, signed, why):
        with self.assertRaisesRegex(IdentityError, why):
            self.identity.open_order(signed)

    def sign(self, box="box-1", **more):
        return self.authority.sign_order(box, {"action": "nothing"}, **more)

    async def test_an_order_from_the_control_center(self):
        order = self.identity.open_order(self.sign(user="Žofie “x”"))
        self.assertEqual((order["action"], order["user"]), ("nothing", "Žofie “x”"))

    async def test_without_a_signature(self):
        for nothing in (None, {"action": "nothing"}, 7):
            self.refused(nothing, "only signed orders")
        for nonsense in ("", "nonsense", self.sign().replace("M", "N", 3)):
            with self.assertLogs("socks4mybox.identity", "WARNING"):
                self.refused(nonsense, "signature of this order is wrong")

    async def test_signed_by_somebody_else(self):
        wrong = "signature of this order is wrong"
        order = {"box": "box-1", "time": time.time(), "action": "nothing"}
        (box,) = self.keys.glob("*/box.pem")
        other = Authority(self.folder / "other")
        with self.assertLogs("socks4mybox.identity", "WARNING"):
            # What the way in has: the server's key, and what boxes have: their own.
            self.refused(sign(self.authority.server_certificate("127.0.0.1"), order), wrong)
            self.refused(sign(box, order), wrong)
            self.refused(self.sign(usage="clientAuth"), wrong)
            self.refused(other.sign_order("box-1", {"action": "nothing"}), wrong)

    async def test_the_authorities_of_the_system_do_not_count(self):
        other = Authority(self.folder / "other")
        signed = other.sign_order("box-1", {"action": "nothing"})
        folder = self.folder / "system"
        folder.mkdir()
        name = openssl("x509", "-noout", "-hash", "-in", other.folder / "ca.pem").strip()
        (folder / f"{name}.0").write_text(other.pem)
        trusted = {"SSL_CERT_DIR": str(folder), "SSL_CERT_FILE": str(other.folder / "ca.pem")}
        with mock.patch.dict(os.environ, trusted):
            # This is how openssl would take it.
            message = self.folder / "message"
            message.write_text(signed)
            openssl("cms", "-verify", "-inform", "PEM", "-in", message)
            with self.assertLogs("socks4mybox.identity", "WARNING"):
                self.refused(signed, "signature of this order is wrong")

    async def test_for_another_box(self):
        self.refused(self.sign("box-2"), "for another box")

    async def test_the_same_one_twice_or_after_a_newer_one(self):
        first, second = self.sign(), self.sign()
        self.identity.open_order(second)
        for old in (second, first):
            self.refused(old, "came twice, or after a newer one")
        # After a restart too.
        self.identity = self.agent()._keys.load("")
        self.refused(second, "came twice")
        self.identity.open_order(self.sign())

    async def test_too_old_or_from_the_future(self):
        for seconds in (-400, 400, float("nan"), float("inf")):
            self.refused(self.sign(time=time.time() + seconds), "too old")
        self.identity.open_order(self.sign(time=time.time() - 200))
        self.identity.open_order(self.sign(time=time.time() + 200))

    async def test_with_a_wrong_clock(self):
        # The key is certified from now on, as in the real control center.
        with mock.patch.object(self.authority, "sign", self.sign_from_now):
            signed = self.sign()
        now = time.time()
        for seconds in (-(2 * DAY), -3600, -310, 310, 3600, 2 * DAY):
            with mock.patch("socks4mybox.identity.time.time", return_value=now + seconds):
                self.refused(signed, "clocks of the box")
        self.identity.open_order(signed)

    def sign_from_now(self, *arguments):
        return Authority.sign(self.authority, *arguments, begins=0)

    async def test_when_the_box_cannot_check_or_store_it(self):
        signed = self.sign()
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.refused(signed, "openssl")
        with self.assertLogs("socks4mybox.identity", "ERROR"):
            with mock.patch("socks4mybox.identity.replace_file", side_effect=OSError("disk full")):
                self.refused(self.sign(), "cannot store")
            (self.identity.folder / "order").write_text("")
            self.refused(self.sign(), "cannot store")

    async def test_a_new_code_does_not_let_the_last_order_in_again(self):
        signed = self.sign()
        self.identity.open_order(signed)
        self.identity = (await self.join())._identity
        self.refused(signed, "came twice")

    async def test_joining_makes_it_the_box_that_the_code_is_for(self):
        # Whoever took over the way in can ask for a certificate for any box.
        signs = self.center._sign
        joining = self.agent(self.center.add_box("box-1"))
        with mock.patch.object(
            self.center, "_sign", lambda request, _name: signs(request, "box-2")
        ):
            with self.assertRaisesRegex(IdentityError, "another box"):
                await joining._report(self.address)
        await joining._report(self.address)
        self.assertEqual(joining._identity.box, "box-1")

    async def test_certificates_have_to_be_from_the_same_authority_and_for_a_box(self):
        other, key = Authority(self.folder / "other"), NewKey.make()
        for authority, usage in ((other, "clientAuth"), (self.authority, "serverAuth")):
            certificate = authority.sign(key.request, "box-1-1", f"extendedKeyUsage={usage}\n")
            with self.assertRaisesRegex(IdentityError, "does not work"):
                self.agent()._keys.renew(self.identity, key, certificate)

    async def test_without_the_box_or_the_time(self):
        for box, given in (("box-1", "now"), ("box-1", None), (None, time.time()), (7, 7)):
            self.refused(self.sign(box, time=given), "does not say")

    async def test_it_never_becomes_another_box(self):
        # Then it would take the orders for that one.
        key = NewKey.make()
        certificate = self.authority.sign(
            key.request, "box-2-1", "extendedKeyUsage=clientAuth\n"
        )
        with self.assertRaisesRegex(IdentityError, "another box"):
            self.agent()._keys.renew(self.identity, key, certificate)
        self.assertEqual(self.agent()._keys.load("").box, "box-1")
