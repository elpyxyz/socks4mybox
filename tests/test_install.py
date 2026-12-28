import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

DEPLOY = Path(__file__).parent.parent / "deploy"

DOCKER = """#!/bin/sh
[ "$1" != version ] || echo 29.0.0
"""


@unittest.skipUnless(shutil.which("git"), "needs git")
class UpdateTests(unittest.TestCase):
    """install.sh up to run.sh, which is a stand-in here that stops it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        programs = self.folder / "bin"
        programs.mkdir()
        docker = programs / "docker"
        docker.write_text(DOCKER)
        docker.chmod(0o755)
        # Nothing here may change the machine that runs the tests.
        self.changes = self.folder / "changes"
        for name in ("apt-get", "dnf", "ip"):
            (programs / name).write_text(f"#!/bin/sh\necho {name} >>'{self.changes}'\n")
            (programs / name).chmod(0o755)
        self.environment = os.environ | {
            "PATH": f"{programs}:{os.environ['PATH']}",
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
        for name in ("install.sh", "common.sh", "project.sh", "packages.sh", "auto-update.sh"):
            shutil.copy(DEPLOY / name, self.origin / "deploy")
        (self.origin / ".env.example").write_text("UI_PASSWORD=\n")
        (self.origin / ".gitignore").write_text(".env\n")
        self.git("init", "-q", "-b", "main")
        self.release("old")
        self.checkout = self.folder / "checkout"
        self.git("clone", "-q", str(self.origin), str(self.checkout))

    def git(self, *arguments, folder=None):
        subprocess.run(
            ("git", *arguments),
            cwd=folder or self.origin,
            env=self.environment,
            check=True,
            capture_output=True,
        )

    def release(self, version, status=3):
        build = self.origin / "deploy" / "run.sh"
        build.write_text(f"#!/bin/sh\necho building {version}\nexit {status}\n")
        build.chmod(0o755)
        self.git("add", ".")
        self.git("commit", "-q", "-m", version)

    def install(self, *options, **settings):
        result = subprocess.run(
            ("./deploy/install.sh", *options),
            cwd=self.checkout,
            env=self.environment | settings,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        return result.returncode, result.stdout

    def test_only_the_owner_of_the_folder_can_change_the_settings(self):
        """Or whoever ran it with sudo could have root start something else at the next
        update."""
        env = self.checkout / ".env"
        given = self.folder / "given"
        chown = self.folder / "bin" / "chown"
        chown.write_text(f"#!/bin/sh\necho \"$@\" >>'{given}'\n")
        chown.chmod(0o755)
        self.install("--without-pull", SUDO_UID="12345", SUDO_GID="12345")
        self.assertEqual(env.stat().st_uid, self.checkout.stat().st_uid)
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)
        self.assertFalse(given.exists(), "it gave the file to somebody else")

    def test_goes_on_with_the_new_version_of_itself(self):
        script = self.origin / "deploy" / "install.sh"
        script.write_text(
            script.read_text().replace("need_docker\n", 'echo "new script: $*"\nneed_docker\n', 1)
        )
        self.release("new")
        status, output = self.install("--without-helper")
        self.assertEqual(status, 3, output)
        self.assertIn("building new", output)
        self.assertIn("new script: --without-pull --without-helper", output)

    def test_keeps_changes_that_are_not_in_the_way(self):
        (self.checkout / ".env.example").write_text("UI_PASSWORD=mine-and-long\n")
        self.release("new")
        self.assertIn("building new", self.install()[1])
        self.assertEqual((self.checkout / ".env.example").read_text(), "UI_PASSWORD=mine-and-long\n")

    def test_stops_when_it_cannot_update(self):
        build = self.checkout / "deploy" / "run.sh"
        mine = build.read_text().replace("old", "mine")
        self.release("new")

        def change_the_same_file():
            build.write_text(mine)

        def lose_the_connection():
            self.git("checkout", "-q", "--", ".", folder=self.checkout)
            self.origin.rename(self.folder / "gone")

        for problem in (change_the_same_file, lose_the_connection):
            with self.subTest(problem.__name__):
                problem()
                before = build.read_text()
                status, output = self.install()
                self.assertEqual(status, 1, output)
                self.assertIn("could not update", output)
                self.assertNotIn("building", output)
                self.assertEqual(build.read_text(), before)
                self.assertFalse((self.checkout / ".env").exists())
        self.assertIn("building old", self.install("--without-pull")[1])

    def test_without_a_branch_or_git_it_installs_what_is_there(self):
        self.release("new")
        self.git("checkout", "-q", "--detach", folder=self.checkout)
        self.assertIn("building old", self.install()[1])
        shutil.rmtree(self.checkout / ".git")
        self.assertIn("building old", self.install()[1])

    def test_does_without_the_helper_until_told_otherwise(self):
        for options in (("--without-helper",), ()):
            self.install(*options)
            self.assertIn("\nRESTART_HELPER=0\n", (self.checkout / ".env").read_text())

    def test_says_how_it_is_updated(self):
        # Not root, and nobody to ask, so it cannot switch automatic updates on.
        user = self.folder / "bin" / "id"
        user.write_text("#!/bin/sh\necho 1000\n")
        user.chmod(0o755)
        self.release("new", status=0)
        env = self.checkout / ".env"
        command = "sudo ./deploy/auto-update.sh on"

        for before, options, after, shown in (
            ("UI_PASSWORD=mine-and-long\nAUTO_UPDATE=1\n", (), "AUTO_UPDATE=1\n", True),
            # From before there was that setting.
            ("UI_PASSWORD=mine-and-long\n", (), "UI_PASSWORD=mine-and-long\n", True),
            ("AUTO_UPDATE=1\n", ("--without-auto-update",), "AUTO_UPDATE=0\n", False),
            ("AUTO_UPDATE=0\n", (), "AUTO_UPDATE=0\n", False),
        ):
            with self.subTest(before=before, options=options):
                env.write_text(before)
                status, output = self.install(*options)
                self.assertEqual(status, 0, output)
                self.assertIn("Updates:  by hand", output)
                self.assertEqual(command in output, shown, output)
                self.assertIn(after, env.read_text())
                self.assertEqual("AUTO_UPDATE" in before, "AUTO_UPDATE" in env.read_text())

    def test_takes_settings_from_the_environment(self):
        env = self.checkout / ".env"
        status, output = self.install(UI_PASSWORD="a$b\\c& #d and more", UI_DOMAIN="x.example")
        self.assertEqual(status, 3, output)
        self.assertEqual(env.read_text(), "UI_PASSWORD='a$b\\c& #d and more'\n")
        self.assertNotIn("a$b", output)
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)

        self.install(UI_PASSWORD="")  # what a missing secret is in many CI systems
        self.assertEqual(env.read_text(), "UI_PASSWORD='a$b\\c& #d and more'\n")
        self.install(UI_PASSWORD="a-new-password")
        self.assertEqual(env.read_text(), "UI_PASSWORD=a-new-password\n")

        for bad in ("a'b", "a\nSOCKS_BIND=0.0.0.0", "eleven-long"):
            with self.subTest(bad):
                status, output = self.install(UI_PASSWORD=bad)
                self.assertEqual(status, 1, output)
                self.assertNotIn(bad, output)
                self.assertEqual(env.read_text(), "UI_PASSWORD=a-new-password\n")

    def test_stops_at_a_short_password(self):
        env = self.checkout / ".env"
        for line in ("UI_PASSWORD=eleven-long", "UI_PASSWORD='eleven-long' # mine"):
            with self.subTest(line):
                env.write_text(line + "\n")
                status, output = self.install()
                self.assertEqual(status, 1, output)
                self.assertIn("at least 12", output)
                self.assertNotIn("eleven-long", output)
                self.assertNotIn("building", output)
        # What this stands for, only Compose knows.
        env.write_text("UI_PASSWORD=${PW}\n")
        self.assertEqual(self.install()[0], 3)

    def test_removes_the_old_helper(self):
        jobs = self.folder / "jobs"
        jobs.write_text("0 1 * * * mine\n@reboot x --watch # socks4mybox helper\n")
        crontab = self.folder / "bin" / "crontab"
        crontab.write_text(
            f"#!/bin/sh\nif [ \"$1\" = -l ]; then cat '{jobs}'; else cat >'{jobs}.new'"
            f" && mv '{jobs}.new' '{jobs}'; fi\n"
        )
        crontab.chmod(0o755)
        (self.checkout / ".helper").write_text("1\n")
        self.assertIn("from your crontab", self.install()[1])
        self.assertEqual(jobs.read_text(), "0 1 * * * mine\n")
        self.assertFalse((self.checkout / ".helper").exists())

    def test_leaves_a_docker_that_will_not_do_as_it_is(self):
        docker = self.folder / "bin" / "docker"
        too_old = [
            (f'[ "$1" = compose ] || echo "{version}"', "has to be 25 or newer")
            for version in ("24.0.7", "9.1", "", "dev")
        ]
        for script, reason in (('[ "$1" != compose ]', "without Compose"), *too_old):
            with self.subTest(script):
                docker.write_text(f"#!/bin/sh\n{script}\n")
                status, output = self.install()
                self.assertEqual(status, 1, output)
                self.assertIn(reason, output)
                self.assertFalse(self.changes.exists())
                self.assertFalse((self.checkout / ".env").exists())

    def test_an_update_changes_nothing_else_on_the_machine(self):
        """Also not if Docker is older than a new installation needs."""
        (self.folder / "bin" / "docker").write_text("#!/bin/sh\n")
        (self.checkout / ".env").write_text("UI_PASSWORD=mine-and-long\n")
        status, output = self.install("--without-pull")
        self.assertEqual(status, 3, output)
        self.assertFalse(self.changes.exists())

    def test_without_root_it_says_how_to_install_docker(self):
        # Every program but Docker, which this machine may have.
        programs = self.folder / "few"
        programs.mkdir()
        for name in ("sh", "dirname", "basename", "id", "sed", "grep", "git"):
            (programs / name).symlink_to(shutil.which(name))
        (programs / "id").unlink()
        (programs / "id").write_text("#!/bin/sh\necho 1000\n")
        (programs / "id").chmod(0o755)
        status, output = self.install("--without-pull", PATH=str(programs))
        self.assertEqual(status, 1, output)
        self.assertIn("sudo ./deploy/install.sh", output)
        self.assertFalse(self.changes.exists())

    def test_unknown_option(self):
        status, output = self.install("--without-help")
        self.assertEqual(status, 1)
        self.assertIn("--without-pull", output)


if __name__ == "__main__":
    unittest.main()
