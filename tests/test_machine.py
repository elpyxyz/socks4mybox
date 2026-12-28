"""Commands for the whole machine: what the service on it takes, and how the proxy passes
them on. With the real systemd it is tested by wireguard.sh."""

import asyncio
import contextlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from socks4mybox import agent, identity, machine
from socks4mybox.agent import Agent
from socks4mybox.machine import Machine, who
from socks4mybox.settings import Settings
from tests.control_center import HOLD_SECONDS, Authority, sign
from tests.test_wireguard import MovingTestCase

ROOT = Path(__file__).parent.parent
_spec = importlib.util.spec_from_file_location("machine_service", ROOT / "deploy" / "machine.py")
service = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(service)

# Stand-ins. This one gives each command a process group instead of a service.
SYSTEMD_RUN = """#!/bin/sh
for file; do :; done
echo $$ >"$UNIT_PID"
exec /bin/sh "$file"
"""
SYSTEMCTL = """#!/bin/sh
[ ! -e "$UNIT_PID" ] || kill -s KILL -- "-$(cat "$UNIT_PID")" 2>/dev/null
"""
# "exec -i <container> python -m socks4mybox.machine /data <action>"
DOCKER = f"""#!/bin/sh
[ ! -e "$PROXY_AWAY" ] || exit 1
[ "$1" != ps ] || {{ echo container; exit; }}
cd '{ROOT}' && exec '{sys.executable}' -m socks4mybox.machine "$DATA" "$8"
"""


class StandIns:
    """Mixed into a test case; ``self.folder`` has to be there."""

    def stand_in(self):
        programs = self.folder / "programs"
        programs.mkdir()
        for name, text in (
            ("systemd-run", SYSTEMD_RUN), ("systemctl", SYSTEMCTL), ("docker", DOCKER),
        ):  # fmt: skip
            (programs / name).write_text(text)
            (programs / name).chmod(0o755)
        self.data = self.folder / "data"
        self.data.mkdir()
        self.away = self.folder / "away"
        self.state = self.folder / "state"
        environment = {
            "PATH": f"{programs}:{os.environ['PATH']}",
            "DATA": str(self.data),
            "PROXY_AWAY": str(self.away),
            "UNIT_PID": str(self.folder / "pid"),
        }
        popen = subprocess.Popen

        def in_a_group(command, **more):
            return popen(command, start_new_session=command[0] == "systemd-run", **more)

        self.said = []
        for patch in (
            mock.patch.dict(os.environ, environment),
            mock.patch.object(service, "STATE", self.state),
            mock.patch.object(service, "TRY_AGAIN_SECONDS", 0.05),
            mock.patch.object(service, "say", self.said.append),
            mock.patch.object(service.subprocess, "Popen", in_a_group),
        ):
            patch.start()
            self.addCleanup(patch.stop)


class SameLimitsTests(unittest.TestCase):
    """The service is one file on its own, so it repeats some limits of the proxy."""

    def test_an_order_is_as_old_for_both(self):
        self.assertEqual(service.ORDER_SECONDS, identity.ORDER_SECONDS)
        self.assertEqual(service.OPENSSL_TIMEOUT, identity.OPENSSL_TIMEOUT)

    def test_each_waits_long_enough_for_the_other(self):
        self.assertGreater(service.PROXY_TIMEOUT, machine.WAIT_SECONDS)
        self.assertLess(service.MOST_STOPPING_SECONDS, machine.THERE_SECONDS)


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command")
class ServiceTests(StandIns, unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.stand_in()
        self.away.touch()  # so that results stay where the tests can see them
        (self.state / "results").mkdir(parents=True)
        self.authority = Authority(self.folder / "center")
        (self.state / "authority.pem").write_text(self.authority.pem)
        self.runner = service.Runner("code")

    def order(self, number, signed):
        return service.carry_out(self.runner, number, signed, "box-1")

    def sign(self, box="box-1", action="run_command", **values):
        return self.authority.sign_order(box, {"action": action} | values)

    def result(self, number):
        path = self.state / "results" / str(number)
        end = time.monotonic() + 10
        while not path.exists() or self.runner._running is not None:
            self.assertLess(time.monotonic(), end, "there is no result")
            time.sleep(0.01)
        came = json.loads(path.read_text())
        self.assertEqual(came.pop("joined"), "code")
        return came

    def run_command(self, command, number=1):
        self.assertIsNone(self.order(number, self.sign(command=command)))
        return self.result(number)

    def refused(self, signed, why):
        came = self.order(9, signed)
        self.assertIsNotNone(came, "it was not refused")
        self.assertIn(why, came["error"])
        self.assertEqual(sorted(came), ["error", "id"])

    def test_what_a_command_printed_and_how_it_ended(self):
        came = self.run_command("echo ä; echo wrong >&2\ncat; exit 3", 7)
        self.assertEqual(
            came, {"id": 7, "error": "", "exit": 3, "output": "ä\nwrong\n", "cut": False}
        )
        self.assertIn("order 7 runs: 'echo ä; echo wrong >&2\\ncat; exit 3'", self.said)
        self.assertEqual(sorted(path.name for path in self.state.glob("[rc]*")), ["results"])

    def test_only_the_end_of_a_long_output(self):
        came = self.run_command("head -c 200000 /dev/zero | tr '\\0' x; echo end")
        self.assertEqual((len(came["output"]), came["cut"]), (64 * 1024, True))
        self.assertTrue(came["output"].endswith("xend\n"))
        # Also if it is no text, which takes more room as text.
        came = self.run_command("head -c 60000 /dev/zero | tr '\\0' '\\377'", 2)
        self.assertLessEqual(len(came["output"].encode()), 64 * 1024)
        self.assertTrue(came["cut"])

    def test_one_at_a_time_until_it_is_stopped(self):
        self.assertIsNone(self.order(1, self.sign(command="echo begun; sleep 60 & sleep 60")))
        self.refused(self.sign(command="id"), "still running")
        while not (self.folder / "pid").exists():
            time.sleep(0.01)
        time.sleep(0.2)
        self.assertEqual(self.order(2, self.sign(action="stop_command")), {"id": 2, "error": ""})
        came = self.result(1)
        self.assertEqual((came["error"], came["exit"]), ("It was stopped.", None))
        self.assertEqual(came["output"], "begun\n")
        self.refused(self.sign(action="stop_command"), "No command is running")
        self.assertEqual(self.run_command("echo next", 3)["output"], "next\n")

    def test_only_from_the_control_center(self):
        order = {"box": "box-1", "time": time.time(), "action": "run_command", "command": "id"}
        other = Authority(self.folder / "other")
        wrong = "did not accept the signature"
        for signed in (
            "", "nonsense", "\ud800", json.dumps(order),
            sign(self.authority.server_certificate("127.0.0.1"), order),
            self.authority.sign_order("box-1", order, usage="clientAuth"),
            other.sign_order("box-1", order),
        ):  # fmt: skip
            self.refused(signed, wrong)
        self.assertFalse((self.state / "last").exists())
        self.assertEqual(self.run_command("true")["exit"], 0)

    def test_only_for_this_box_now_and_once(self):
        self.refused(self.sign("box-2", command="id"), "another box")
        now = time.time()
        for given in (now - 400, now + 400, float("nan"), float("inf"), "now", None, True):
            self.refused(self.sign(command="id", time=given), "too old")
        older, signed = self.sign(command="true"), self.sign(command="true")
        self.assertIsNone(self.order(1, signed))
        self.result(1)
        # After a restart, too.
        self.runner = service.Runner("code")
        self.refused(signed, "came twice")
        self.refused(older, "after a newer one")

    def test_nothing_runs_if_the_time_cannot_be_stored(self):
        with mock.patch.object(service, "write", side_effect=OSError("disk full")):
            self.refused(self.sign(command="id"), "cannot store")
        (self.state / "last").write_text("")
        self.refused(self.sign(command="id"), "cannot store")

    def test_what_a_command_can_be(self):
        for command, why in (
            (None, "no command"), (["id"], "no command"), ("", "no command"), (" \n", "no command"),
            ("a\0b", "control characters"), ("a\x1b[2J", "control characters"),
            ("a\rb", "control characters"), ("\ud800", "control characters"),
            ("ä" * 2001, "4000 bytes"),
        ):  # fmt: skip
            with self.subTest(command):
                self.refused(self.sign(command=command), why)
        self.refused(self.sign(action="wireguard"), "does not know")
        self.refused(self.sign(action="add_user", user="bob"), "does not know")
        self.assertEqual(self.run_command(":\t" + "ä" * 1999)["exit"], 0)

    def test_after_a_restart_in_the_middle(self):
        (self.state / "running").write_text("5")
        service.Runner("code").clean_up()
        came = json.loads((self.state / "results" / "5").read_text())
        self.assertIn("restarted while this ran", came["error"])
        self.assertIsNone(came["exit"])
        # But what it said before counts.
        (self.state / "running").write_text("5")
        before = '{"id": 5}'
        (self.state / "results" / "5").write_text(before)
        service.Runner("code").clean_up()
        self.assertEqual((self.state / "results" / "5").read_text(), before)

    def test_a_command_that_fills_the_disk(self):
        with mock.patch.object(self.runner, "deliver"):
            written = service.write

            def write(path, text):
                if path.parent.name == "results":
                    raise OSError("disk full")
                written(path, text)

            with mock.patch.object(service, "write", write):
                self.assertIsNone(self.order(1, self.sign(command="echo full")))
                while self.runner._running is not None:
                    time.sleep(0.01)
        self.assertEqual(self.runner._results[0]["output"], "full\n")
        self.assertEqual(self.run_command("echo next", 2)["output"], "next\n")
        self.away.unlink()
        self.assertTrue(self.runner.deliver())
        self.assertEqual(len(list((self.data / "machine" / "results").iterdir())), 2)

    def test_what_it_started_elsewhere_does_not_hold_it_up(self):
        started = time.monotonic()
        # As if systemd-run had put it in a unit of its own.
        came = self.run_command("setsid sleep 6 & echo ended")
        self.assertEqual((came["output"], came["exit"]), ("ended\n", 0))
        self.assertLess(time.monotonic() - started, 5)

    def test_a_proxy_that_sends_without_end(self):
        self.away.unlink()
        docker = self.folder / "programs" / "docker"
        docker.write_text("#!/bin/sh\n[ $1 != ps ] || { echo container; exit; }\nexec yes\n")
        self.assertIsNone(service.ask_proxy("wait", {}))


class CommandsTests(StandIns, MovingTestCase):
    """All the way from the control center to the machine and back."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stand_in()
        self.keys = self.data / "control-center"
        self.center.hold_seconds = HOLD_SECONDS
        for name, seconds in (
            ("ASK_SECONDS", 0.05), ("NOTICE_SECONDS", 0.05), ("RESULT_SECONDS", 0.05),
        ):  # fmt: skip
            patch = mock.patch.object(agent, name, seconds)
            patch.start()
            self.addCleanup(patch.stop)

    def agent(self, code="", database=None):
        moving = super().agent(code, database)
        moving._machine = Machine(self.data / "machine")
        return moving

    async def start(self, code=None):
        joined: Agent = self.agent(self.center.add_box("box-1") if code is None else code)
        self.proxy.configure(
            Settings(control_center_host="127.0.0.1", control_center_port=self.center.port)
        )
        running = asyncio.create_task(joined.run())

        async def stop():
            running.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await running

        self.addAsyncCleanup(stop)
        before = len(self.center.reports)
        await self.until(lambda: len(self.center.reports) > before)
        return joined

    def pin(self, box="box-1", fingerprint=None):
        service.pin(box, fingerprint or self.center.authority.fingerprint)

    async def switch_on(self):
        """The service, in a process of its own as it never ends."""
        await asyncio.to_thread(self.pin)
        code = (
            "import importlib.util, pathlib, sys\n"
            f"s = importlib.util.spec_from_file_location('m', {str(ROOT / 'deploy/machine.py')!r})\n"
            "m = importlib.util.module_from_spec(s); s.loader.exec_module(m)\n"
            f"m.STATE = pathlib.Path({str(self.state)!r}); m.TRY_AGAIN_SECONDS = 0.05\n"
            "m.serve()"
        )
        # The stand-in for systemd-run needs a group of its own; see in_a_group.
        run = self.folder / "programs" / "systemd-run"
        run.write_text(SYSTEMD_RUN.replace("exec /bin/sh", "exec setsid -w /bin/sh"))
        serving = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL)

        def end():
            serving.kill()
            serving.wait()

        self.addCleanup(end)

    def order(self, number, **order):
        self.center.orders = [self.center.order(number, **order)]

    def done(self):
        return [done for _, report in self.center.reports for done in report["done"]]

    async def test_there_and_back_although_other_orders_are_refused(self):
        joined = await self.start()
        self.assertEqual(self.center.reports[-1][1]["machine"], "refuse")
        self.assertEqual(self.center.reports[-1][1]["orders"], "refuse")
        await asyncio.sleep(0.2)
        self.assertNotIn("/v1/orders", self.center.asked)
        await self.switch_on()
        with self.assertLogs("socks4mybox") as logs:
            await self.until(lambda: "/v1/orders" in self.center.asked)
            self.order(7, action="run_command", command="echo s3cret")
            await self.until(self.done)
            self.order(8, action="remove_user", user="alice")
            await self.until(lambda: len(self.done()) == 2)
        first, second = self.done()
        self.assertEqual(
            first, {"id": 7, "error": "", "exit": 0, "output": "s3cret\n", "cut": False}
        )
        self.assertIn("does not allow", second["error"])
        self.assertNotIn("s3cret", str(logs.output))
        self.assertEqual((await joined.report())["machine"], "allow")
        # The box only forgets them once it has the answer to its report.
        await self.until(lambda: not joined._reports._done)
        self.assertEqual((await joined.report())["done"], [])

    async def test_a_result_waits_until_the_control_center_has_it(self):
        joined = await self.start()
        result = {"id": 7, "error": "", "exit": 0, "output": "x", "cut": False}
        now = who(joined._identity)["joined"]
        self.tunnel.broken = True
        with self.assertLogs("socks4mybox", "WARNING"):
            joined._machine.finish({"joined": now, **result})
            # It may not have said anything yet, as it does so after the first report.
            said = joined._said
            await self.until(lambda: not said.get("reports", "reporting").startswith("reporting"))
        self.assertEqual(joined._results(), [result])
        self.tunnel.broken = False
        await joined._report(self.address)
        self.assertEqual((self.done(), joined._results()), ([result], []))
        # What is from before a new join code is for nobody.
        joined._machine.finish({"joined": "another", **result})
        self.assertEqual(joined._results(), [])
        self.assertEqual(list(joined._machine._results.iterdir()), [])

    async def test_only_through_wireguard(self):
        self.center.way = None
        with self.assertLogs("socks4mybox.agent", "WARNING"):
            joined = await self.start()
        self.there(joined)
        self.assertTrue(joined._machine.takes_commands_for(joined._identity))
        self.assertFalse(joined._takes_commands)
        with self.assertLogs("socks4mybox.agent", "WARNING"):
            signed = self.center.order(7, action="run_command", command="id")["signed"]
            error = await joined._carry_out(7, signed, joined._identity)
        self.assertIn("does not take commands", error)
        self.assertFalse((self.data / "machine" / "orders").exists())
        # Nor does any output go another way.
        result = {"id": 7, "error": "", "exit": 0, "output": "x", "cut": False}
        joined._machine.finish({"joined": who(joined._identity)["joined"], **result})
        self.assertEqual((await joined.report())["done"], [])
        # An address in the machine's own WireGuard counts, until it changes.
        joined._address_in_wireguard = "127.0.0.1"
        self.assertTrue(joined._takes_commands)
        self.assertEqual((await joined.report())["done"], [result])
        self.proxy.configure(self.proxy.settings.changed({"control_center_host": "example.com"}))
        self.assertFalse(joined._takes_commands)

    async def test_an_address_on_the_internet_is_not_in_wireguard(self):
        self.center.way = {}
        for private in (False, True):
            joined = self.agent(self.center.add_box("box-1"))
            with (
                mock.patch.object(agent, "is_private", return_value=private),
                self.assertLogs("socks4mybox.agent"),
            ):
                await joined._report(self.address)
            self.assertEqual(joined._in_wireguard(joined._identity), private)

    def there(self, agent, **other):
        folder = self.data / "machine"
        folder.mkdir(exist_ok=True)
        (folder / "service").write_text(json.dumps(who(agent._identity) | other))

    async def test_a_new_join_code_or_a_service_that_is_gone_switches_it_off(self):
        joined = await self.start()
        self.assertFalse(joined._takes_commands)
        self.there(joined)
        self.assertTrue(joined._takes_commands)
        for other in ({"joined": "another"}, {"box": "box-2"}):
            self.there(joined, **other)
            self.assertFalse(joined._takes_commands)
        self.there(joined)
        os.utime(self.data / "machine" / "service", (0, 0))
        self.assertFalse(joined._takes_commands)
        # A damaged file does not end the agent.
        (self.data / "machine" / "service").write_text("{")
        self.assertFalse(joined._takes_commands)

    async def test_switching_it_on_takes_the_right_box_and_fingerprint(self):
        with self.assertRaisesRegex(SystemExit, "has not joined"):
            await asyncio.to_thread(self.pin)
        await self.start()
        with self.assertRaisesRegex(SystemExit, "fingerprint"):
            await asyncio.to_thread(self.pin, "box-1", "0" * 64)
        with self.assertRaisesRegex(SystemExit, "not box-2"):
            await asyncio.to_thread(self.pin, "box-2")
        self.assertFalse(self.state.exists())
        await asyncio.to_thread(self.pin)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.state / "authority.pem").read_text(), self.center.authority.pem)


class WaitingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.machine = Machine(Path(folder.name) / "machine")

    def test_orders_come_in_turn_and_once(self):
        for number in (10, 9):
            self.machine.pass_on(number, f"signed {number}")
        reading, writing = os.pipe()
        with os.fdopen(reading) as open_input, mock.patch("sys.stdin", open_input):
            for number in (9, 10):
                self.assertEqual(
                    json.loads(self.machine.wait({})), {"id": number, "signed": f"signed {number}"}
                )
            # The service has gone, so an order stays for the next one.
            self.machine.pass_on(11, "signed")
            os.close(writing)
            self.assertEqual(self.machine.wait({}), "")
            self.assertEqual(len(list(self.machine._orders.iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
