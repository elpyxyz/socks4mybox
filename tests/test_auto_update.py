import os
import shutil
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path

DEPLOY = Path(__file__).parent.parent / "deploy"
URL = "https://github.com/test/test.git"


@unittest.skipUnless(shutil.which("git"), "needs git")
class AutoUpdateTests(unittest.TestCase):
    """auto-update.sh with stand-ins for Docker, GitHub's answer about the tests, and
    update.sh, which only says what it was asked to install."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.passed = self.folder / "passed"
        self.passed.write_text("1")
        self.program("docker", "")
        self.program(
            "curl",
            f"""echo "$*" >'{self.folder}/asked'
count=$(cat '{self.passed}') || exit 22
echo "{{ \\"total_count\\": $count, \\"workflow_runs\\": [] }}\"""",
        )
        self.environment = os.environ | {
            "PATH": f"{self.folder / 'bin'}:{os.environ['PATH']}",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            **{
                f"GIT_{role}_{key}": value
                for role in ("AUTHOR", "COMMITTER")
                for key, value in (("NAME", "Test"), ("EMAIL", "test@example.com"))
            },
        }

        self.origin = self.folder / "origin"
        (self.origin / "deploy").mkdir(parents=True)
        for name in ("auto-update.sh", "common.sh", "project.sh"):
            shutil.copy(DEPLOY / name, self.origin / "deploy")
        update = self.origin / "deploy" / "update.sh"
        update.write_text('#!/bin/sh\necho "installing $*"\n')
        update.chmod(0o755)
        (self.origin / ".gitignore").write_text(".env\n")
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.release("v0.1.0")
        self.checkout = self.folder / "checkout"
        self.git("clone", "-q", str(self.origin), str(self.checkout))
        (self.checkout / ".env").write_text("")
        self.in_checkout("remote", "set-url", "origin", URL)
        self.in_checkout("config", f"url.{self.origin}.insteadOf", URL)

    def program(self, name, text):
        path = self.folder / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\n{text}\n")
        path.chmod(0o755)

    def git(self, *arguments, folder=None):
        return subprocess.run(
            ("git", *arguments),
            cwd=folder or self.origin,
            env=self.environment,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def in_checkout(self, *arguments):
        return self.git(*arguments, folder=self.checkout)

    def release(self, tag=None):
        """A new commit, and its tag."""
        self.git("commit", "-q", "--allow-empty", "-m", tag or "not released")
        if tag:
            self.git("tag", tag)

    def look(self, action="now"):
        result = subprocess.run(
            ("./deploy/auto-update.sh", action),
            cwd=self.checkout,
            env=self.environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        return result.returncode, result.stdout

    def expect(self, text, status=0):
        actual, output = self.look()
        self.assertIn(text, output)
        self.assertEqual(actual, status, output)
        if "installing" not in text:
            self.assertNotIn("installing", output)

    def test_installs_the_newest_release_and_not_what_came_after_it(self):
        for tag in ("v0.2.0", "v0.10.0-beta", "v0.10.0", "v0.9.0"):
            self.release(tag)
        self.release()
        self.expect("installing v0.10.0\n")
        asked = (self.folder / "asked").read_text()
        self.assertIn("/repos/test/test/actions/workflows/tests.yml/runs?", asked)
        self.assertIn(self.git("rev-parse", "v0.10.0"), asked)

    def test_does_nothing_without_a_new_release(self):
        self.release()
        self.expect("v0.1.0, is installed")
        self.in_checkout("merge", "-q", "--ff-only", "origin/main")
        self.expect("v0.1.0, is installed")

    def test_ignores_other_tags_and_other_branches(self):
        for tag in ("0.2.0", "v0.2", "v0.2.0;x", "version", "v9"):
            self.release(tag)
        self.git("checkout", "-q", "-b", "other")
        self.release("v0.3.0")
        self.expect("v0.1.0, is installed")

    def test_waits_for_the_tests(self):
        self.release("v0.2.0")
        self.passed.write_text("0")
        self.expect("have not passed", status=1)
        self.passed.unlink()
        self.expect("could not ask GitHub", status=1)
        self.passed.write_text("1")
        self.expect("installing v0.2.0")

    def test_does_not_repeat_a_version_that_somebody_went_back_from(self):
        self.release("v0.2.0")
        self.release()
        self.in_checkout("fetch", "-q")
        self.in_checkout("update-ref", "refs/deploy/skip", "origin/main")
        self.expect("Not installing v0.2.0")
        self.release("v0.3.0")
        self.expect("installing v0.3.0")

    def test_stops_when_a_release_was_moved(self):
        self.release()
        self.git("tag", "-f", "v0.1.0")
        self.expect("could not look for a new release", status=1)

    def test_needs_a_checkout_from_github(self):
        self.in_checkout("remote", "set-url", "origin", "https://github.com.example.net/a/b")
        self.expect("not a git checkout", status=1)

    def test_updates_a_folder_that_is_at_a_release(self):
        self.in_checkout("checkout", "-q", "v0.1.0")
        self.in_checkout("branch", "-q", "-D", "main")
        self.expect("v0.1.0, is installed")
        self.assertEqual(self.in_checkout("symbolic-ref", "HEAD"), "refs/heads/main")
        self.in_checkout("checkout", "-q", "v0.1.0")
        self.release("v0.2.0")
        self.expect("installing v0.2.0")

    def test_leaves_a_folder_with_your_own_work_as_it_is(self):
        self.release("v0.2.0")
        self.in_checkout("checkout", "-q", "-b", "mine")
        self.expect("on a branch of your own", status=1)
        self.in_checkout("checkout", "-q", "--detach")
        self.in_checkout("commit", "-q", "--allow-empty", "-m", "mine")
        before = self.in_checkout("rev-parse", "HEAD")
        self.expect("commits of your own", status=1)
        self.assertEqual(self.in_checkout("rev-parse", "HEAD"), before)

    def replace_update(self, text):
        """What update.sh does in the version that is installed."""
        (self.checkout / "deploy" / "update.sh").write_text(f"#!/bin/sh\n{text}\n")

    def test_an_update_that_fails_is_a_failure(self):
        self.release("v0.2.0")
        self.replace_update("echo installing; exit 3")
        self.expect("installing", status=3)

    def test_when_stopped_it_waits_until_the_old_version_is_back(self):
        self.release("v0.2.0")
        self.replace_update("trap 'sleep 0.5; echo back; exit 1' TERM; echo ready; sleep 1")
        looking = subprocess.Popen(
            ("./deploy/auto-update.sh", "now"),
            cwd=self.checkout,
            env=self.environment,
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        self.assertEqual(looking.stdout.readline(), "ready\n")
        os.killpg(looking.pid, signal.SIGTERM)  # all of it, as systemd does
        output, _ = looking.communicate(timeout=10)
        self.assertEqual((output, looking.returncode), ("back\n", 1))

    def test_an_update_may_change_the_script_that_runs_it(self):
        self.release("v0.2.0")
        for status in (0, 3):
            script = self.checkout / "deploy" / "auto-update.sh"
            before = script.read_text()
            # In place, which is worse than what git does.
            self.replace_update(
                "yes 'echo the new one' | head -n 2000 >deploy/auto-update.sh"
                f"; echo installing; exit {status}"
            )
            actual, output = self.look()
            self.assertEqual((actual, output), (status, "installing\n"))
            script.write_text(before)

    def test_unknown_action(self):
        status, output = self.look("maybe")
        self.assertEqual(status, 1)
        self.assertIn("on, off or now", output)


if __name__ == "__main__":
    unittest.main()
