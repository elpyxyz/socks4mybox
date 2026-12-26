import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from socks4mybox.__main__ import PASSWORD_VARIABLE, parse_args
from socks4mybox.users import load_users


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

    def test_private_network_is_blocked_unless_allowed(self):
        self.assertFalse(parse_args([]).settings.allow_private)
        self.assertTrue(parse_args(["--private-network", "allow"]).settings.allow_private)
        self.assert_rejected("--private-network", "")

    def test_block_networks(self):
        for text, networks in (
            ("", []),
            ("9.9.9.9, 2606:4700::1/32", ["9.9.9.9/32", "2606:4700::/32"]),
        ):
            blocked = parse_args(["--block-networks", text]).settings.block_networks
            self.assertEqual([str(network) for network in blocked], networks)
        self.assert_rejected("--block-networks", "example.com")

    def test_control_socket_mode(self):
        self.assertEqual(parse_args([]).control_socket_mode, 0o600)
        args = parse_args(["--control-socket-mode", "666"])
        self.assertEqual(args.control_socket_mode, 0o666)
        for text in ("rw", "999", "1777"):
            self.assert_rejected("--control-socket-mode", text)

    def test_udp_ports(self):
        self.assertIsNone(parse_args([]).udp_ports)
        for text, ports in (("20000-20099", range(20000, 20100)), ("53", range(53, 54))):
            self.assertEqual(parse_args(["--udp-ports", text]).udp_ports, ports)
        for text in ("", "0-5", "9-5", "5-70000", "a-b", "1-2-3"):
            with self.subTest(text=text):
                self.assert_rejected("--udp-ports", text)

    def test_udp_address(self):
        self.assertIsNone(parse_args([]).settings.udp_address)
        for text, address in (("0.0.0.0", "0.0.0.0"), ("[::1]", "::1")):
            self.assertEqual(parse_args(["--udp-address", text]).settings.udp_address, address)
        self.assert_rejected("--udp-address", "example.com")

    def test_control_center(self):
        settings = parse_args([]).settings
        self.assertEqual(settings.control_center_host, "")
        self.assertEqual(settings.control_center_port, 443)
        self.assertEqual(parse_args(["--control-center-host="]).settings, settings)
        settings = parse_args(
            [
                *("--control-center-host", "Control.example.com"),
                *("--control-center-port", "8443", "--control-center-keys", "keys"),
            ]
        ).settings
        self.assertEqual(settings.control_center_host, "control.example.com")
        self.assertEqual(settings.control_center_port, 8443)
        self.assert_rejected("--control-center-host", "control.example.com")  # no keys
        self.assert_rejected(
            *("--control-center-host", "https://control.example.com"),
            *("--control-center-keys", "keys"),
        )
        for text in ("", "0", "65536", "x"):
            self.assert_rejected("--control-center-port", text)

    def test_web_ui_needs_database_and_password(self):
        web_ui = ["--control-socket", "x.sock", "--database", "x.db", "--host", "0.0.0.0"]
        with mock.patch.dict(os.environ, {PASSWORD_VARIABLE: ""}):
            self.assert_rejected(*web_ui)
        with mock.patch.dict(os.environ, {PASSWORD_VARIABLE: "eleven-long"}):
            self.assert_rejected(*web_ui)
        with mock.patch.dict(os.environ, {PASSWORD_VARIABLE: "long-enough!"}):
            self.assert_rejected("--control-socket", "x.sock", "--users-file", "x")
            self.assert_rejected("--database", "x.db")
            parse_args(web_ui)
            # The file to move users from may not exist.
            parse_args([*web_ui, "--users-file", "/nonexistent/users.txt"])
        self.assert_rejected("--users-file", "/nonexistent/users.txt")

    def test_local_is_what_docker_publishes(self):
        for argv, local in (
            ([], True),
            (["--host", "0.0.0.0", "--published-host", "127.0.0.1"], True),
            (["--host", "0.0.0.0", "--published-host", "0.0.0.0"], False),
            (["--host", "0.0.0.0", "--published-host", "[::1]"], True),
            (["--published-host", "192.168.1.5"], False),
            (["--host", "0.0.0.0"], False),
        ):
            with self.subTest(argv=argv):
                args = parse_args([*argv, "--allow-anonymous"])
                self.assertEqual(args.local, local)

    def test_anonymous(self):
        self.assert_rejected("--anonymous", "never")
        self.assert_rejected("--anonymous", "yes")
        web_ui = ["--control-socket", "x.sock", "--database", "x.db"]
        with mock.patch.dict(os.environ, {PASSWORD_VARIABLE: "long-enough!"}):
            self.assertEqual(parse_args(web_ui).settings.anonymous, "local")
            args = parse_args([*web_ui, "--anonymous", "never"])
            self.assertEqual(args.settings.anonymous, "never")
        # Whoever starts it with users by hand wants them to log in.
        with mock.patch("socks4mybox.__main__.load_users", return_value={"a": "b"}):
            args = parse_args(["--users-file", "x"])
        self.assertEqual(args.settings.anonymous, "never")

    def test_gssapi_options_need_a_keytab(self):
        self.assert_rejected("--gssapi-principal", "alice@EXAMPLE.COM")
        self.assert_rejected("--gssapi-allow-unprotected")

    def test_unusable_gssapi_setup_is_rejected(self):
        # Whether for the missing file or the missing package.
        self.assert_rejected("--gssapi-keytab", "/nonexistent/socks.keytab")

    def test_gssapi_counts_as_a_login(self):
        with mock.patch("socks4mybox.__main__.GssapiLogin") as login:
            args = parse_args(
                ["--host", "0.0.0.0", "--gssapi-keytab", "k", "--gssapi-principal", "a@R"]
            )
        login.assert_called_once_with("k", principals=["a@R"], allow_unprotected=False)
        self.assertIs(args.gssapi, login.return_value)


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
