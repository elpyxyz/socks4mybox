"""What the control center learns about the machine itself."""

import platform
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from socks4mybox.system import System

DEBIAN = """\
# A comment
PRETTY_NAME="Debian GNU/Linux 13 (trixie)"
NAME="Debian GNU/Linux"
VERSION_ID="13"

ID=debian
"""
UNKNOWN = {"os": None, "os_id": None, "os_like": None}


class SystemTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "os-release"

    def os(self, content=None):
        """What it says about the operating system, if the file has this."""
        if content is not None:
            self.file.write_bytes(content.encode() if isinstance(content, str) else content)
        system = System(self.file).to_json()
        return {name: system[name] for name in UNKNOWN}

    def test_reads_the_operating_system(self):
        self.assertEqual(
            self.os(DEBIAN),
            {"os": "Debian GNU/Linux 13 (trixie)", "os_id": "debian", "os_like": ""},
        )

    def test_reads_what_it_is_like_and_other_quotes(self):
        self.assertEqual(
            self.os("ID='rocky'\nID_LIKE=\"rhel centos fedora\"\nPRETTY_NAME=\"A \\\"B\\\"\"\n"),
            {"os": 'A "B"', "os_id": "rocky", "os_like": "rhel centos fedora"},
        )

    def test_does_not_know_what_it_was_not_told(self):
        self.assertEqual(self.os(), UNKNOWN)
        self.assertEqual(self.os(""), UNKNOWN)

    def test_one_bad_line_does_not_hide_the_others(self):
        self.assertEqual(self.os('NAME="never ends\n' + DEBIAN)["os_id"], "debian")

    def test_leaves_out_what_the_control_center_would_not_take(self):
        self.assertEqual(self.os(f"ID={'x' * 101}\nPRETTY_NAME='a\tb'\n"), UNKNOWN | {"os_like": ""})
        self.assertEqual(self.os(b"\xff\xfe\x00"), UNKNOWN)

    def test_reads_the_file_again_each_time(self):
        system = System(self.file)
        self.assertIsNone(system.to_json()["os_id"])
        self.file.write_text(DEBIAN)
        self.assertEqual(system.to_json()["os_id"], "debian")

    def test_a_mac_has_no_such_file(self):
        with mock.patch("platform.mac_ver", return_value=("26.1", ("", "", ""), "arm64")):
            self.assertEqual(self.os(), {"os": "macOS 26.1", "os_id": "macos", "os_like": ""})

    @unittest.skipUnless(Path("/proc/uptime").exists(), "needs Linux")
    def test_when_the_machine_started(self):
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        booted = System(self.file).to_json()["booted"]
        self.assertIs(type(booted), int)
        self.assertAlmostEqual(booted, time.time() - uptime, delta=2)

    def test_the_architecture(self):
        self.assertEqual(System(self.file).to_json()["arch"], platform.machine())
        with mock.patch("platform.machine", return_value=""):
            self.assertIsNone(System(self.file).to_json()["arch"])
