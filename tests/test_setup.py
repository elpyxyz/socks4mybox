import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SETUP = Path(__file__).parent.parent / "deploy" / "setup.sh"


class SetupTests(unittest.TestCase):
    """setup.sh where it has to stop. tests/setup.sh has it install things."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.programs = Path(folder.name)
        self.log = self.programs / "installed"
        self.program("id", "echo 0")
        for manager in ("apt-get", "dnf"):
            self.program(manager, f"echo {manager} >>'{self.log}'")

    def program(self, name, script):
        file = self.programs / name
        file.write_text(f"#!/bin/sh\n{script}\n")
        file.chmod(0o755)

    def refuses(self, reason, *options):
        result = subprocess.run(
            (SETUP, *options),
            env=os.environ | {"PATH": f"{self.programs}:{os.environ['PATH']}"},
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(reason, result.stderr)
        self.assertFalse(self.log.exists())

    def test_needs_root(self):
        self.program("id", "echo 1000")
        self.refuses("sudo")

    def test_takes_no_options(self):
        self.refuses("no options", "--help")

    def test_leaves_a_docker_that_will_not_do_as_it_is(self):
        self.program("docker", '[ "$1" != compose ]')
        self.refuses("without Compose")
        for version in ("24.0.7", "9.1", "", "dev"):
            with self.subTest(version):
                self.program("docker", f'[ "$1" = compose ] || echo "{version}"')
                self.refuses("has to be 25 or newer")


if __name__ == "__main__":
    unittest.main()
