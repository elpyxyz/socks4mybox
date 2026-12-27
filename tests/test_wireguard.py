"""Moving into WireGuard after joining. The network itself is tested by wireguard.sh."""

import asyncio
import json
import stat
import time
import unittest
from unittest import mock

from socks4mybox import agent, tunnel
from socks4mybox.agent import Agent
from socks4mybox.settings import Settings
from socks4mybox.tunnel import Tunnel
from socks4mybox.wireguard import Way, WireGuard
from tests.control_center import WAY
from tests.test_agent import AgentTestCase

KEY = "a" * 42 + "A="
CENTER = {"center_key": KEY, "center_endpoint": "control.example.com:51820"}


class ShortTunnel(Tunnel):
    """Leads straight to the test's control center, unless it is broken."""

    port = 0
    broken = False
    used = 0

    async def _connect(self, way):
        if self.broken:
            raise OSError("no route")
        self.used += 1
        return await asyncio.open_connection("127.0.0.1", self.port)


class MovingTestCase(AgentTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.commands = []

        def run(*command, given=""):
            self.commands.append((command, given))
            return KEY + "\n"

        patch = mock.patch.object(tunnel, "_run", run)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("shared", "private"):
            (self.folder / name).mkdir()
        self.tunnel = ShortTunnel(self.folder / "private", self.folder / "shared")
        self.tunnel.port = self.center.port
        server = await self.tunnel.start()
        self.addCleanup(server.close)
        self.center.way = CENTER

    def agent(self, code="", database=None):
        self.proxy.configure(Settings(control_center_host="127.0.0.1"))
        wireguard = WireGuard(self.folder / "shared")
        return Agent(self.proxy, str(self.keys), code, database, wireguard=wireguard)


class MovingTests(MovingTestCase):
    async def test_everything_goes_through_wireguard_once_it_works(self):
        with self.assertLogs(agent.log, "INFO") as logs:
            joined = await self.join()
        self.assertEqual(
            self.center.asked,
            ["/v1/ca", "/v1/join", "/v1/wireguard", "/v1/ca", "/v1/report"],
        )
        self.assertEqual(self.tunnel.used, 2)
        self.assertEqual(self.center.wireguard_keys, {"box-1": KEY})
        self.assertIn("from now on only through WireGuard", "\n".join(logs.output))
        await joined._follow_orders(self.address, joined._identity)
        joined._identity = mock.Mock(wraps=joined._identity, renew_from=0, ends=time.time() + 99)
        joined._identity.folder = next(self.keys.glob("*/"))
        joined._identity.box = "box-1"
        await joined._report(self.address)
        self.assertEqual(self.center.asked[-3:], ["/v1/orders", "/v1/report", "/v1/renew"])
        self.assertEqual(self.tunnel.used, 5)

    async def test_it_never_goes_back(self):
        await self.join()
        self.tunnel.broken = True
        asked = len(self.center.asked)
        for again in (self.agent(self.codes[0]), self.agent()):  # as after a restart
            with self.assertRaises(OSError), self.assertLogs(tunnel.log, "WARNING"):
                await again._report(self.address)
        self.assertEqual(len(self.center.asked), asked)
        self.tunnel.broken = False
        await again._report(self.address)
        self.assertEqual(self.center.asked[asked:], ["/v1/report"])

    async def test_a_new_code_starts_anew(self):
        await self.join()
        await self.join()
        self.assertEqual(self.center.asked.count("/v1/wireguard"), 2)

    async def test_a_box_that_joined_before_moves_too(self):
        self.center.way = None
        with self.assertLogs(agent.log, "WARNING") as logs:
            await self.join()
        self.assertIn("refused /v1/wireguard with status 404", logs.output[0])
        self.assertEqual(self.center.asked[-1], "/v1/report")
        self.assertEqual(self.tunnel.used, 0)
        self.center.way = CENTER
        await self.agent()._report(self.address)
        self.assertEqual(self.tunnel.used, 2)

    async def test_it_stays_on_its_way_if_wireguard_does_not_work(self):
        self.tunnel.broken = True
        with self.assertLogs("socks4mybox", "WARNING") as logs:
            joined = await self.join()
            await joined._report(self.address)
        self.assertIn("WireGuard does not work", "\n".join(logs.output))
        # It does not try again each time.
        self.assertEqual(self.center.asked[2:], ["/v1/wireguard", "/v1/report", "/v1/report"])
        self.tunnel.broken = False
        joined._try_wireguard_at = 0
        await joined._report(self.address)
        self.assertEqual(self.tunnel.used, 2)

    async def test_it_waits_for_the_other_container(self):
        key = self.folder / "shared" / "public.key"
        text = key.read_text()
        key.unlink()
        joined = await self.join()
        self.assertNotIn("/v1/wireguard", self.center.asked)
        key.write_text(text)
        await joined._report(self.address)
        self.assertEqual(self.tunnel.used, 2)

    async def test_an_address_in_wireguard_needs_no_other(self):
        self.center.way = {}
        with self.assertLogs(agent.log, "INFO") as logs:
            await self.join()
        self.assertIn("leads through WireGuard already", "\n".join(logs.output))
        self.assertFalse([line for line in logs.output if line.startswith("WARNING")])
        self.assertEqual(self.center.asked[-2:], ["/v1/wireguard", "/v1/report"])
        self.assertEqual(self.tunnel.used, 0)

    async def test_it_takes_only_what_the_control_center_signed_for_this(self):
        sign = self.center.authority.sign_order
        way = WAY | CENTER | {"action": "wireguard"}
        self.center.way = None
        joined = await self.join()
        for signed in (
            sign("box-2", way),
            sign("box-1", way, time=time.time() - 600),
            sign("box-1", way, usage="clientAuth"),
            sign("box-1", way | {"action": "disconnect"}),
            sign("box-1", way | {"center_address": "8.8.8.8"}),
            json.dumps(way),
            None,
        ):
            answer = json.dumps({"signed": signed})
            joined._try_wireguard_at = 0
            with (
                self.subTest(signed),
                mock.patch.object(self.center, "_answer", lambda *_, a=answer: (200, a)),
            ):
                await joined._report(self.address)
                self.assertIsNone(joined._way(joined._identity))
        self.assertEqual(self.tunnel.used, 0)

    async def test_the_answer_is_no_order(self):
        joined = await self.join()
        self.assertNotIn("order", self.files())
        signed = self.center.authority.sign_order("box-1", WAY | {"action": "wireguard"})
        self.proxy.configure(self.proxy.settings.changed({"control_center_orders": "allow"}))
        self.assertIn("does not know", await joined._carry_out(1, signed, joined._identity))

    async def test_somebody_else_at_the_other_end(self):
        other = await self.start_center("other")
        self.tunnel.port = other.port
        with self.assertLogs("socks4mybox", "WARNING") as logs:
            joined = await self.join()
        self.assertIn("certificate is not right", "\n".join(logs.output))
        self.assertIsNone(joined._way(joined._identity))
        self.assertEqual(other.asked, [])

    async def test_the_network_is_set_up_once(self):
        joined = await self.join()
        adding = ("ip", "link", "add", "wg0", "type", "wireguard")
        await joined._report(self.address)
        ran = [command for command, _ in self.commands]
        self.assertEqual(ran.count(adding), 1)
        self.assertIn(("ip", "address", "add", "10.77.0.16/32", "dev", "wg0"), ran)
        self.assertIn(("ip", "route", "add", "10.77.0.1/32", "dev", "wg0"), ran)
        settings = [given for command, given in self.commands if command[1] == "syncconf"]
        self.assertEqual(len(settings), 3)
        self.assertIn("AllowedIPs = 10.77.0.1/32\n", settings[0])
        private = self.folder / "private" / "private.key"
        self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o600)


class WayTests(unittest.TestCase):
    def test_good_ones(self):
        self.assertEqual(Way.parse(WAY | CENTER).center_endpoint, "control.example.com:51820")
        ipv6 = Way.parse(WAY | CENTER | {"center_endpoint": "[2001:db8::1]:51820"})
        self.assertEqual(ipv6.center_endpoint, "[2001:db8::1]:51820")

    def test_bad_ones(self):
        for name, value in (
            ("address", "10.77.0.16/8"),
            ("address", "127.0.0.1"),
            ("center_address", "8.8.8.8"),
            ("center_address", "0.0.0.0"),
            ("center_address", "169.254.169.254"),
            ("center_port", 0),
            ("center_port", "7443"),
            ("center_key", KEY + "\nPostUp = x"),
            ("center_key", "short"),
            ("center_endpoint", "control.example.com"),
            ("center_endpoint", ":51820"),
            ("center_endpoint", "a\nb:51820"),
            ("center_endpoint", None),
        ):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                Way.parse(WAY | CENTER | {name: value})
        for data in ({}, [], None, WAY):
            with self.subTest(data), self.assertRaises(ValueError):
                Way.parse(data)


class CommandTests(unittest.TestCase):
    def test_what_a_command_complains_about(self):
        with self.assertRaisesRegex(ValueError, "sh -c.*: no such device"):
            tunnel._run("sh", "-c", "echo no such device >&2; exit 1")
        self.assertEqual(tunnel._run("cat", given="x"), "x")


if __name__ == "__main__":
    unittest.main()
