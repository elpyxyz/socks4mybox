import contextlib
import io
import os
import tempfile
import unittest

from socks4mybox.__main__ import load_users, parse_args


class ArgumentTests(unittest.TestCase):
    def assert_rejected(self, *argv):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_args(argv)

    def test_defaults_are_local_only(self):
        args = parse_args([])
        self.assertEqual((args.host, args.port, args.users), ("127.0.0.1", 1080, None))

    def test_public_address_needs_users_or_explicit_consent(self):
        for host in ("0.0.0.0", "::", "192.168.1.5", "", "example.com"):
            with self.subTest(host=host):
                self.assert_rejected("--host", host)
        self.assertTrue(parse_args(["--host", "0.0.0.0", "--allow-anonymous"]))

    def test_loopback_needs_nothing(self):
        for host in ("127.0.0.1", "::1", "localhost"):
            parse_args(["--host", host])

    def test_bad_port(self):
        self.assert_rejected("--port", "70000")


class UsersFileTests(unittest.TestCase):
    def load(self, text):
        handle, path = tempfile.mkstemp()
        self.addCleanup(os.unlink, path)
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        return load_users(path)

    def test_reads_users(self):
        text = "# people\n\nalice:s3cret\nbob:with:colon \n"
        self.assertEqual(self.load(text), {"alice": "s3cret", "bob": "with:colon "})

    def test_rejects_bad_files(self):
        for text in ("", "alice\n", ":pw\n", "alice:\n", "a:1\na:2\n", f"a:{'x' * 256}\n"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.load(text)
