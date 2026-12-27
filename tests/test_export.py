import csv
import io
import logging
import sqlite3

from socks4mybox.export import activity
from socks4mybox.records import Event, Usage
from tests.test_control import PASSWORD, ControlTestCase


def rows(content):
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


class ExportTests(ControlTestCase):
    async def export(self, what):
        return await self.control._export(what)

    async def test_needs_a_login(self):
        for what in ("database", "activity", "traffic", "logs"):
            self.assertEqual((await self.call(f"export/{what}"))[0], 401)
        await self.log_in()
        self.assertEqual((await self.call("export/passwd"))[0], 404)
        self.assertEqual((await self.call("export/database", {}))[0], 404)

    async def test_over_http(self):
        await self.log_in()
        status, answer, extra = await self.control._route(
            "GET", "/api/export/database", {"cookie": self.cookie}, b""
        )
        self.assertEqual((status, extra), (200, []))
        self.assertTrue(answer.startswith(b"SQLite format 3\0"))

    async def test_database(self):
        await self.log_in()
        await self.call("settings/save", {"connections_per_user": 7})
        await self.call("password", {"current": PASSWORD, "new": "a much better one"})
        hashes = self.database.settings()["ui_password"]
        self.database.save_user("removed-user", "x" * 12)
        self.database.remove_user("removed-user")
        # Not saved yet by itself.
        self.proxy.usage["alice"] = Usage(1, 20, 30)
        content = await self.export("database")
        for secret in (*hashes, "ui_password", "removed-user"):
            self.assertNotIn(secret.encode(), content)
        copy = sqlite3.connect(":memory:")
        self.addCleanup(copy.close)
        copy.deserialize(content)
        self.assertEqual(copy.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(copy.execute("PRAGMA user_version").fetchone(), (4,))
        self.assertEqual(copy.execute("SELECT name FROM users").fetchall(), [("alice",)])
        self.assertEqual(
            copy.execute("SELECT name FROM settings").fetchall(), [("connections_per_user",)]
        )
        self.assertEqual(
            copy.execute("SELECT user, sent FROM traffic").fetchall(), [("alice", 20)]
        )
        # The proxy still has its own.
        self.assertIn("ui_password", self.database.settings())

    async def test_tables(self):
        self.proxy.usage["alice"] = Usage(1, 20, 30)
        self.proxy.events.append(Event("closed", "192.0.2.1", "alice", "a.example:443"))
        self.proxy.events.append(Event("login", "192.0.2.2", '=1+1,"\n', time=0))
        header, latest, first = rows(await self.export("activity"))
        self.assertEqual(
            latest[:4], ["1970-01-01 00:00:00", "login", '\'=1+1,"\n', "192.0.2.2"]
        )
        self.assertEqual(first[4], "a.example:443")
        self.assertEqual(len(header), len(first))
        self.assertEqual(rows(await self.export("traffic"))[1][1:], ["alice", "1", "20", "30"])

    async def test_logs(self):
        self.control._logs.handle(
            logging.makeLogRecord({"msg": "=1+1", "levelno": logging.ERROR, "created": 0, "user": "alice"})
        )
        self.assertEqual(
            rows(await self.export("logs"))[1:],
            [["1970-01-01 00:00:00", "error", "Proxy", "alice", "'=1+1"]],
        )

    async def test_formulas_and_odd_text(self):
        names = ["+1", "-1", "@SUM(A1)", "\t=1", "ž", "\ud800"]
        table = rows(activity(Event("login", "", name) for name in names))
        for name, row in zip(names, table[1:], strict=True):
            expected = "?" if name == "\ud800" else name
            self.assertEqual(row[2], expected if name == "ž" or expected == "?" else f"'{name}")

    async def test_formulas_where_a_semicolon_separates_cells(self):
        for name, expected in (
            ("x;=1+1", "x;'=1+1"),
            ('x; "=1+1', "x;' \"=1+1"),
            ("\r=1", "\r'=1"),
            ("x\n@A1", "x\n'@A1"),
            ("a-b;c=d", "a-b;c=d"),
        ):
            with self.subTest(name=name):
                self.assertEqual(rows(activity([Event("login", "", name)]))[1][2], expected)
