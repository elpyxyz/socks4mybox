import asyncio
import os
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from socks4mybox import restart
from socks4mybox.control import ControlServer
from socks4mybox.restart import RestartRequests, check, check_domain, check_memory
from tests.test_control import PASSWORD, ControlTestCase

SCRIPT = Path(__file__).parent.parent / "deploy" / "apply-settings.sh"
REQUEST = "UI_DOMAIN=proxy.example.com\nPROXY_MEMORY=1024\n"

BAD_DOMAINS = (
    "localhost",
    "192.0.2.1",
    "a..example.com",
    "-a.example.com",
    "https://example.com",
    "example.com:443",
    "a.example.com b.example.com",
    "example.com\nUI_PASSWORD=x",
    "example.com{",
    "$(id).example.com",
    f"{'a' * 64}.com",
    "a." * 126 + "com",
)


class CheckTests(unittest.TestCase):
    def test_domains(self):
        for text, domain in (
            ("", ""),
            (" Proxy.Example.com. ", "proxy.example.com"),
            ("xn--bcher-kva.example", "xn--bcher-kva.example"),
        ):
            self.assertEqual(check_domain(text), domain)
        for text in BAD_DOMAINS:
            with self.subTest(text=text), self.assertRaises(ValueError):
                check_domain(text)

    def test_memory(self):
        self.assertEqual(check_memory(" 256 "), "256")
        for value in ("255", "4097", "", "5e2", "512.5", "٥١٢"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                check_memory(value)


    def test_changes(self):
        now = {
            "SOCKS_BIND": "127.0.0.1",
            "SOCKS_PORT": "1080",
            "UDP_PORTS": "20000-20099",
            "UI_DOMAIN": "",
            "UI_BIND": "127.0.0.1",
            "UI_PORT": "8088",
            "PROXY_MEMORY": "512",
            "SOMETHING_ELSE": "x",
        }
        same = {name: value for name, value in now.items() if name != "SOMETHING_ELSE"}
        self.assertEqual(check({}, now), same)
        for name, text, value in (
            ("SOCKS_BIND", " 0.0.0.0", "0.0.0.0"),
            ("SOCKS_BIND", "::1", "[::1]"),
            ("UI_BIND", "[FD00::1]", "[fd00::1]"),
            ("UI_PORT", "08089", "8089"),
            ("UDP_PORTS", "3000", "3000"),
            ("UDP_PORTS", "3000 - 3999", "3000-3999"),
        ):
            with self.subTest(name=name, text=text):
                self.assertEqual(check({name: text}, now), {**same, name: value})
        for changes in (
            {"SOCKS_BIND": "localhost"},
            {"SOCKS_BIND": ""},
            {"SOCKS_BIND": "fe80::1%eth0"},
            {"SOCKS_PORT": "0"},
            {"SOCKS_PORT": "65536"},
            {"SOCKS_PORT": "8088"},
            {"SOCKS_PORT": "8088", "UI_BIND": "0.0.0.0"},
            {"UI_PORT": "443", "UI_DOMAIN": "proxy.example.com"},
            {"UDP_PORTS": "3000-4000"},
            {"UDP_PORTS": "3001-3000"},
            {"UDP_PORTS": "-3000"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                check(changes, now)
        # Two addresses can have the same port each.
        check({"SOCKS_PORT": "8088", "UI_BIND": "192.0.2.1"}, now)
        # What is there already may stay, as Docker started with it.
        odd = {**now, "UDP_PORTS": "20000-30000"}
        self.assertEqual(check({"UI_PORT": "81"}, odd)["UDP_PORTS"], "20000-30000")


class RequestTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.requests = RestartRequests(folder.name)

    def test_from_asking_to_done(self):
        self.assertEqual(
            self.requests.state(), {"request": None, "watched": False, "error": ""}
        )
        self.assertEqual(self.requests.take(), "")
        self.requests.ask({"UI_DOMAIN": "proxy.example.com", "PROXY_MEMORY": "1024"})
        self.assertFalse(self.requests.state()["request"]["applying"])
        self.assertEqual(self.requests.wait(), REQUEST)
        # The script may be gone, so only its word counts.
        self.assertFalse(self.requests.state()["request"]["applying"])
        self.requests.start("UI_DOMAIN=\nPROXY_MEMORY=512")
        self.assertFalse(self.requests.state()["request"]["applying"])
        self.requests.start(REQUEST.strip())
        self.assertEqual(
            self.requests.state(),
            {
                "request": {
                    "values": {"UI_DOMAIN": "proxy.example.com", "PROXY_MEMORY": "1024"},
                    "applying": True,
                },
                "watched": True,
                "error": "",
            },
        )
        # The shell drops the last line's end.
        self.requests.finish(REQUEST.strip())
        self.assertIsNone(self.requests.state()["request"])

    def test_failure_is_shown_until_the_next_request(self):
        self.requests.ask({"PROXY_MEMORY": "512"})
        self.requests.finish(self.requests.take(), "port taken")
        self.assertEqual(self.requests.state()["error"], "port taken")
        self.requests.ask({"PROXY_MEMORY": "512"})
        self.assertEqual(self.requests.state()["error"], "")

    def test_a_newer_request_is_not_finished_with_the_old_one(self):
        self.requests.ask({"PROXY_MEMORY": "512"})
        old = self.requests.take()
        self.requests.ask({"PROXY_MEMORY": "1024"})
        self.requests.finish(old)
        self.assertEqual(self.requests.state()["request"]["values"]["PROXY_MEMORY"], "1024")

    def test_waiting_ends(self):
        with mock.patch.object(restart, "WAIT_SECONDS", -1):
            self.assertEqual(self.requests.wait(), "")


class RestartApiTests(ControlTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.requests = RestartRequests(os.path.dirname(self.path))
        self.control._restarts = self.requests
        await self.log_in()

    def lookup(self, **outcome):
        loop = asyncio.get_running_loop()
        return mock.patch.object(loop, "getaddrinfo", mock.AsyncMock(**outcome))

    async def test_asking_and_cancelling(self):
        with self.lookup(return_value=[]):
            status, _, _ = await self.call(
                "restart", {"UI_DOMAIN": "Proxy.example.com", "PROXY_MEMORY": "1024"}
            )
        self.assertEqual(status, 200)
        _, _, answer = await self.call("settings")
        self.assertEqual(answer["restart"]["request"]["values"]["UI_DOMAIN"], "proxy.example.com")
        await self.call("restart/cancel", {})
        self.assertIsNone(self.requests.state()["request"])

    async def test_what_is_refused(self):
        with self.lookup(side_effect=socket.gaierror):
            for data in (
                {"PROXY_MEMORY": "1"},
                {"PROXY_MEMORY": 512},
                {"UI_PASSWORD": "x"},
                {"UI_DOMAIN": "a b", "PROXY_MEMORY": "512"},
                {"UI_DOMAIN": "typo.example.com", "PROXY_MEMORY": "512"},
            ):
                with self.subTest(data=data):
                    self.assertEqual((await self.call("restart", data))[0], 400)
        self.assertIsNone(self.requests.state()["request"])

    async def test_an_unusual_domain_may_stay(self):
        for domain in ("localhost", "a.example.com, b.example.com"):
            self.control._docker = {"UI_DOMAIN": domain}
            with self.subTest(domain=domain), self.lookup(side_effect=socket.gaierror):
                answer = await self.call("restart", {"UI_DOMAIN": domain, "PROXY_MEMORY": "1024"})
                self.assertEqual(answer[0], 200)
                self.assertEqual(self.requests.state()["request"]["values"]["UI_DOMAIN"], domain)
                answer = await self.call(
                    "restart", {"UI_DOMAIN": "localhost, x.example", "PROXY_MEMORY": "1024"}
                )
                self.assertEqual(answer[0], 400)

    async def test_not_without_docker(self):
        self.control._restarts = None
        answer = await self.call("restart", {"UI_DOMAIN": "", "PROXY_MEMORY": "512"})
        self.assertEqual(answer[0], 404)
        self.assertIsNone((await self.call("settings"))[2]["restart"])

    async def test_memory_decides_how_many_connections_there_can_be(self):
        def start(memory):
            return ControlServer(
                self.proxy, self.database, PASSWORD, {"PROXY_MEMORY": str(memory)}
            )

        first = self.proxy.settings
        control = start(1024)
        await control._save_settings(
            {"connections_in_total": 1710, "block_networks": ["9.9.9.9"]}
        )
        self.proxy.configure(first)
        start(512)
        self.assertEqual(self.proxy.settings.connections_in_total, 750)
        self.assertEqual(len(self.proxy.settings.block_networks), 1)
        self.proxy.configure(first)
        start(256)
        self.assertEqual(self.proxy.settings.connections_in_total, 270)
        self.assertEqual(self.proxy.settings.connections_per_user, 270)
        self.assertEqual(len(self.proxy.settings.block_networks), 1)

    async def test_another_memory_limit_keeps_what_was_saved(self):
        first = self.proxy.settings

        def start(memory):
            self.proxy.configure(first)
            return ControlServer(
                self.proxy, self.database, PASSWORD, {"PROXY_MEMORY": str(memory)}
            )

        def limits():
            settings = self.proxy.settings
            return settings.connections_in_total, settings.connections_per_user

        await start(512)._save_settings(
            {"connections_in_total": 600, "connections_per_user": 50}
        )
        for memory, expected in ((400, (540, 50)), (256, (270, 50)), (512, (600, 50))):
            start(memory)
            self.assertEqual(limits(), expected)
        # Nor does saving something else while there is less.
        await start(256)._save_settings({"connections_in_total": 270, "wrong_passwords": 5})
        start(512)
        self.assertEqual(limits(), (600, 50))
        # Saved while there is less, it also stays.
        await start(256)._save_settings({"connections_in_total": 100})
        start(1024)
        self.assertEqual(limits(), (100, 50))
        # Older versions noted what fitted in the memory as the default.
        self.database.save_settings({"connections_in_total": ("90", "270")})
        start(256)
        self.assertEqual(limits(), (90, 50))

    async def test_wrong_passwords(self):
        await self.call("settings/save", {"wrong_passwords": 3})
        for expected in (403, 403, 403, 429):
            self.assertEqual((await self.try_password("wrong"))[0], expected)
        for _ in range(3):
            self.assertFalse((await self.socks_login(self.proxy, "alice", "bad"))[1])
        self.assertFalse((await self.socks_login(self.proxy, "alice", "s3cret"))[1])


FAKE_DOCKER = """#!/bin/sh
echo "$*" >>calls
case "$*" in
*"restart /data take"*) cat request ;;
*"restart /data finish"*) shift 9; printf '%s|' "$@" >finished ;;
*"exec -T helper"*) [ -e helper-runs ] ;;
*" up "*) cp .env "env-$(grep -c ' up ' calls)"
    if [ "$HANG" ]; then rm -f hanging; touch hanging; sleep 5; fi
    if [ "$STOPPED" ]; then touch .stopped; fi
    if grep -q "$FAIL_WITH" .env; then echo "caddy-1 (7bd0f680ba1eb62d): port is taken"; exit 1; fi ;;
esac
"""


@unittest.skipUnless(os.name == "posix", "needs a shell")
class ScriptTests(unittest.TestCase):
    """The script on the machine, with a stand-in for Docker."""

    ENV = "# mine\nUI_PASSWORD=a$b\\c&\nUI_DOMAIN=old.example.com\nUI_PORT=8088\n"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        shutil.copytree(SCRIPT.parent, self.folder / "deploy")
        docker = self.folder / "docker"
        docker.write_text(FAKE_DOCKER)
        docker.chmod(0o755)
        self.env = self.folder / ".env"
        self.env.write_text(self.ENV)
        self.env.chmod(0o600)

    def environment(self, fail_with="^$", stopped="", hang=""):
        return {
            "PATH": f"{self.folder}:{os.environ['PATH']}",
            "FAIL_WITH": fail_with,
            "STOPPED": stopped,
            "HANG": hang,
        }

    def run_script(self, request, fail_with="^$", stopped=""):
        (self.folder / "request").write_text(request)
        return subprocess.run(
            [self.folder / "deploy" / SCRIPT.name],
            env=self.environment(fail_with, stopped),
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_applies(self):
        done = self.run_script(REQUEST)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            self.env.read_text(),
            self.ENV.replace("old.", "proxy.") + "PROXY_MEMORY=1024\n",
        )
        self.assertEqual(stat.S_IMODE(self.env.stat().st_mode), 0o600)
        self.assertEqual((self.folder / "finished").read_text(), REQUEST.strip() + "|")

    def test_an_unusual_domain_may_stay(self):
        for line, domain in (
            ("UI_DOMAIN=localhost", "localhost"),
            ('export UI_DOMAIN = "a.example, b.example" # two', "a.example, b.example"),
            ("UI_DOMAIN='localhost'", "localhost"),
            ("UI_DOMAIN=x.example\nUI_DOMAIN=localhost  # mine", "localhost"),
        ):
            with self.subTest(line=line):
                self.env.write_text(f"{line}\nPROXY_MEMORY=512\n")
                done = self.run_script(f"UI_DOMAIN={domain}\nPROXY_MEMORY=1024\n")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.env.read_text(), f"{line}\nPROXY_MEMORY=1024\n")
                done = self.run_script(f"UI_DOMAIN={domain}x y\nPROXY_MEMORY=600\n")
                self.assertEqual(done.returncode, 1)

    def test_addresses_and_ports(self):
        self.env.write_text("SOCKS_BIND=127.0.0.1\nUDP_PORTS=1-9999\n")
        good = (
            "SOCKS_BIND=0.0.0.0\nSOCKS_PORT=1081\nUDP_PORTS=1-9999\n"
            "UI_BIND=[::1]\nUI_PORT=65535\nPROXY_MEMORY=512\n"
        )
        done = self.run_script(good)
        self.assertEqual(done.returncode, 0, done.stderr)
        after = self.env.read_text()
        self.assertEqual(sorted(after.splitlines()), sorted(good.splitlines()))
        for line in (
            "SOCKS_BIND=",
            "SOCKS_BIND=256.0.0.1",
            "SOCKS_BIND=1.2.3",
            "SOCKS_BIND=0.0.0.0:22",
            "UI_BIND=::1",
            "UI_BIND=[::1]x",
            "UI_BIND=$(id)",
            "SOCKS_PORT=0",
            "SOCKS_PORT=65536",
            "UI_PORT=80:80",
            "UI_PORT=08088",
            "UDP_PORTS=1-1001",
            "UDP_PORTS=2-1",
            "UDP_PORTS=1-2-3",
            "UDP_PORTS=1-",
        ):
            with self.subTest(line=line):
                self.assertEqual(self.run_script(line + "\n").returncode, 1)
                self.assertEqual(self.env.read_text(), after)

    def test_restart_without_changes(self):
        self.env.write_text("UI_PORT=8088\n")
        self.assertEqual(self.run_script("UI_PORT=8088\n").returncode, 0)
        self.assertEqual(self.env.read_text(), "UI_PORT=8088\n")

    def test_no_domain(self):
        self.assertEqual(
            self.run_script("UI_DOMAIN=\nPROXY_MEMORY=512\n").returncode, 0
        )
        self.assertIn("\nUI_DOMAIN=\n", self.env.read_text())

    def test_goes_back_if_the_start_fails(self):
        done = self.run_script(REQUEST, fail_with="proxy.example.com")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(self.env.read_text(), self.ENV)
        self.assertEqual((self.folder / "env-2").read_text(), self.ENV)
        self.assertIn("caddy-1: port is taken", (self.folder / "finished").read_text())

    def start_and_hang(self):
        (self.folder / "request").write_text(REQUEST)
        script = subprocess.Popen(
            [self.folder / "deploy" / SCRIPT.name],
            env=self.environment(hang="yes"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(500):
            if (self.folder / "hanging").exists():
                break
            time.sleep(0.01)
        self.assertIn("proxy.example.com", self.env.read_text())
        old = self.folder / ".env.before"
        self.assertEqual(old.read_text(), self.ENV)
        self.assertEqual(stat.S_IMODE(old.stat().st_mode), 0o600)
        return script

    def stop_while_starting(self, signal_number):
        """Run it, and send the signal to it and what it runs, as a terminal does."""
        script = self.start_and_hang()
        os.killpg(script.pid, signal_number)
        script.wait(10)

    def test_leaves_a_change_in_progress_alone(self):
        script = self.start_and_hang()
        done = self.run_script(REQUEST)
        self.assertEqual(done.returncode, 1)
        self.assertIn("another run", done.stderr)
        self.assertIn("proxy.example.com", self.env.read_text())
        os.killpg(script.pid, signal.SIGTERM)
        script.wait(10)
        self.assertEqual(self.env.read_text(), self.ENV)

    def test_goes_back_if_interrupted(self):
        for signal_number in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=signal_number):
                self.stop_while_starting(signal_number)
                self.assertEqual(self.env.read_text(), self.ENV)
                self.assertFalse((self.folder / ".env.before").exists())
                self.assertIn("interrupted", (self.folder / "finished").read_text())
                (self.folder / "hanging").unlink()

    def test_goes_back_after_the_machine_stopped(self):
        self.stop_while_starting(signal.SIGKILL)
        self.assertNotEqual(self.env.read_text(), self.ENV)
        # The next run tries the same again, and it fails.
        done = self.run_script(REQUEST, fail_with="proxy.example.com")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(self.env.read_text(), self.ENV)
        self.assertFalse((self.folder / ".env.before").exists())

    def test_keeps_what_was_edited_after_the_machine_stopped(self):
        self.stop_while_starting(signal.SIGKILL)
        time.sleep(0.05)
        edited = self.ENV.replace("old.", "mine.")
        self.env.write_text(edited)
        self.assertEqual(self.run_script("").returncode, 1)
        self.assertEqual(self.env.read_text(), edited)

    def test_changes_nothing_without_a_copy(self):
        (self.folder / ".env.before.new").mkdir()
        self.assertEqual(self.run_script(REQUEST).returncode, 1)
        self.assertEqual(self.env.read_text(), self.ENV)
        self.assertNotIn(" up ", (self.folder / "calls").read_text())
        self.assertIn("nothing changed", (self.folder / "finished").read_text())

    def test_does_not_start_again_what_was_stopped_meanwhile(self):
        self.run_script(REQUEST, fail_with="proxy.example.com", stopped="yes")
        self.assertEqual(self.env.read_text(), self.ENV)
        self.assertFalse((self.folder / "env-2").exists())

    def test_does_not_trust_the_container(self):
        requests = [f"UI_DOMAIN={domain}\nPROXY_MEMORY=512\n" for domain in BAD_DOMAINS]
        requests.remove("UI_DOMAIN=example.com\nUI_PASSWORD=x\nPROXY_MEMORY=512\n")
        for memory in ("", "255", "4097", "0512", "1e3", "512m", "512\nPROXY_MEMORY=600"):
            requests.append(f"UI_DOMAIN=\nPROXY_MEMORY={memory}\n")
        requests.append("UI_DOMAIN=a.example\nUI_DOMAIN=b.example\nPROXY_MEMORY=512\n")
        for request in requests:
            with self.subTest(request=request):
                self.assertEqual(self.run_script(request).returncode, 1)
                self.assertEqual(self.env.read_text(), self.ENV)
        # Other names are left out.
        self.run_script(REQUEST + "UI_PASSWORD=x\nBLOCK_NETWORKS=\n")
        self.assertNotIn("BLOCK_NETWORKS", self.env.read_text())
        self.assertIn("UI_PASSWORD=a$b\\c&\n", self.env.read_text())

    def test_leaves_it_to_the_helper_if_that_runs(self):
        (self.folder / "helper-runs").touch()
        done = self.run_script(REQUEST)
        self.assertEqual(done.returncode, 1)
        self.assertIn("the helper container is running", done.stderr)
        self.assertEqual(self.env.read_text(), self.ENV)

    def test_the_service_of_an_older_version_ends(self):
        # Without an error, as systemd would start it again.
        subprocess.run(
            [self.folder / "deploy" / SCRIPT.name, "--watch"],
            env=self.environment(),
            check=True,
            capture_output=True,
            timeout=20,
        )
        self.assertFalse((self.folder / "calls").exists())

    def test_does_not_start_the_helper_which_may_run_it(self):
        self.run_script(REQUEST)
        starts = [
            line
            for line in (self.folder / "calls").read_text().splitlines()
            if " up " in line
        ]
        self.assertEqual(len(starts), 1)
        self.assertTrue(starts[0].endswith(" proxy caddy"), starts)
        self.assertNotIn("--remove-orphans", starts[0])

    def test_nothing_waiting(self):
        self.assertEqual(self.run_script("").returncode, 1)
        self.assertNotIn(" up ", (self.folder / "calls").read_text())
