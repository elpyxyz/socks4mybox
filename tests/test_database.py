import asyncio
import contextlib
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from socks4mybox.__main__ import open_database
from socks4mybox.database import Database, DatabaseError
from socks4mybox.logs import KEPT_PER_EVENT, LogEntry
from socks4mybox.passwords import NOBODY, Secret, hash_password
from socks4mybox.records import Event, Usage
from tests.test_server import ServerTestCase


class DatabaseTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "proxy.db")
        self.users_file = os.path.join(folder.name, "users.txt")

    def open(self, *args):
        database = Database(self.path, *args)
        self.addCleanup(database.close)
        return database


class DatabaseTests(DatabaseTestCase):
    def test_passwords_are_not_in_the_file(self):
        database = self.open(lambda: {"alice": "s3cret-pass"})
        database.save_user("bob", "other-pass")
        with open(self.path, "rb") as file:
            content = file.read()
        self.assertIn(b"alice", content)
        self.assertNotIn(b"s3cret-pass", content)
        self.assertNotIn(b"other-pass", content)
        self.assertFalse(database.users()["bob"].matches(b"s3cret-pass"))
        self.assertTrue(database.users()["bob"].matches(b"other-pass"))

    def test_events_replace_the_ones_before(self):
        database = self.open()
        events = [
            Event("login", "192.0.2.1:5", "ž", detail="wrong login"),
            Event("closed", "[::1]:5", None, "example.com:443", sent=2**40, seconds=1.5),
        ]
        database.record("2026-12-24", {}, events[:1])
        database.record("2026-12-24", {}, events)
        database.record("2026-12-24", {"alice": Usage(1, 2, 3)}, None)
        self.assertEqual(database.events(), events)

    def test_traffic_adds_up_by_day_and_user_and_ages_out(self):
        database = self.open()
        for day, user, sent in (
            ("2025-12-23", "alice", 1000),
            ("2026-12-23", "alice", 1),
            ("2026-12-24", "alice", 10),
            ("2026-12-24", "alice", 20),
            ("2026-12-24", None, 100),
        ):
            database.record(day, {user: Usage(1, sent, 0)}, [])
        self.assertEqual(
            [(day["day"], day["opened"], day["sent"]) for day in database.days()],
            [("2026-12-23", 1, 1), ("2026-12-24", 3, 130)],
        )
        self.assertEqual(
            [(day["day"], day["opened"], day["sent"]) for day in database.user_days("alice")],
            [("2026-12-23", 1, 1), ("2026-12-24", 2, 30)],
        )
        self.assertEqual(database.user_days("bob"), [])
        usage = database.usage()
        self.assertEqual((usage["alice"]["sent"], usage[""]["sent"]), (31, 100))

    def test_logs_keep_the_latest_of_each_event(self):
        database = self.open()
        rare = LogEntry(1, "error", "Rare", "alice", 1.5, "ž", private=True)
        many = [
            LogEntry(number, "info", "Often", None, float(number), "")
            for number in range(2, KEPT_PER_EVENT + 5)
        ]
        database.add_logs([rare, *many[:50]])
        database.add_logs(many[50:])
        self.assertEqual(database.logs(), [rare, *many[-KEPT_PER_EVENT:]])

    def test_a_file_of_version_2_gets_logs(self):
        self.open(lambda: {"alice": "s3cret"}).close()
        with contextlib.closing(sqlite3.connect(self.path)) as old:
            old.execute("DROP TABLE logs")
            old.execute("PRAGMA user_version = 2")
        new = self.open(lambda: self.fail("not new"))
        self.assertEqual((list(new.users()), new.logs()), (["alice"], []))

    def test_a_file_of_version_3_keeps_its_logs(self):
        self.open(lambda: {"alice": "s3cret"}).close()
        with contextlib.closing(sqlite3.connect(self.path)) as old:
            old.execute("ALTER TABLE logs DROP COLUMN user")
            old.execute("INSERT INTO logs VALUES (5, 'info', 'Proxy', 1.5, 'old', 0)")
            old.execute("PRAGMA user_version = 3")
            old.commit()
        new = self.open(lambda: self.fail("not new"))
        kept = LogEntry(5, "info", "Proxy", None, 1.5, "old")
        added = LogEntry(6, "info", "Proxy", "alice", 2.5, "new")
        new.add_logs([added])
        self.assertEqual(new.logs(), [kept, added])

    def test_a_file_of_version_1_keeps_its_users(self):
        self.open(lambda: {"alice": "s3cret"}).close()
        with contextlib.closing(sqlite3.connect(self.path)) as old:
            old.execute("DROP TABLE settings")
            old.execute("DROP TABLE logs")
            old.execute("PRAGMA user_version = 1")
        new = self.open(lambda: self.fail("not new"))
        self.assertEqual(list(new.users()), ["alice"])
        self.assertEqual(new.settings(), {})
        new.save_settings({"a": ("1", "2")})
        new.close()
        self.assertEqual(self.open().settings(), {"a": ("1", "2")})

    def test_what_is_deleted_is_not_left_in_the_file(self):
        names = [f"removed-{number}" for number in range(200)]
        self.open().close()
        with contextlib.closing(sqlite3.connect(self.path)) as old:
            old.execute("PRAGMA secure_delete = OFF")
            old.executemany("INSERT INTO users VALUES (?, '')", ((name,) for name in names))
            old.commit()
            old.execute("DELETE FROM users")
            old.commit()
        self.assertTrue(self.is_in_file(b"removed-"))
        database = self.open()
        self.assertFalse(self.is_in_file(b"removed-"))
        database.save_hashed_user("alice", "x")
        self.assertTrue(self.is_in_file(b"alice"))
        database.remove_user("alice")
        self.assertFalse(self.is_in_file(b"alice"))

    def is_in_file(self, text):
        with open(self.path, "rb") as file:
            return text in file.read()

    def test_unusable_files(self):
        with self.assertRaises(DatabaseError):
            Database("/nonexistent/proxy.db")
        with open(self.path, "w") as file:
            file.write("alice:s3cret\n" * 100)
        with self.assertRaises(DatabaseError):
            Database(self.path)
        os.unlink(self.path)
        with contextlib.closing(sqlite3.connect(self.path)) as newer:
            newer.execute("PRAGMA user_version = 99")
        with self.assertRaisesRegex(DatabaseError, "newer version"):
            Database(self.path)


class MoveTests(DatabaseTestCase):
    def start(self):
        with self.assertLogs(level="INFO") as logs:
            database = open_database(self.path, self.users_file)
            self.addCleanup(database.close)
        return database, "\n".join(logs.output)

    def write(self, text):
        with open(self.users_file, "w") as file:
            file.write(text)

    def test_users_move_from_the_file_once(self):
        self.write("alice:s3cret\nbob:with:colon\n")
        database, logs = self.start()
        self.assertIn("plain text", logs)
        self.assertTrue(database.users()["bob"].matches(b"with:colon"))
        database.remove_user("alice")
        database.close()
        # The file is still there, but must not bring removed users back.
        database, _ = self.start()
        self.assertEqual(list(database.users()), ["bob"])

    def test_a_bad_file_can_be_corrected(self):
        self.write("alice\n")
        with self.assertRaises(ValueError):
            open_database(self.path, self.users_file)
        self.write("alice:s3cret\n")
        self.assertEqual(list(self.start()[0].users()), ["alice"])

    def test_no_file(self):
        database, logs = self.start()
        self.assertEqual(database.users(), {})
        self.assertNotIn("plain text", logs)


class HashedLoginTests(ServerTestCase):
    async def accepts(self, proxy, name, password):
        return (await self.socks_login(proxy, name, password))[1]

    async def test_only_the_first_login_is_slow(self):
        proxy = await self.start_proxy(
            users={"alice": Secret(hashed=hash_password("s3cret"))}
        )
        with mock.patch.object(
            Secret, "matches", autospec=True, side_effect=Secret.matches
        ) as slow:
            # Many at once, as a browser does, need only one check.
            logins = await asyncio.gather(
                *(self.accepts(proxy, "alice", "s3cret") for _ in range(20))
            )
            self.assertTrue(all(logins))
            self.assertEqual(slow.call_count, 1)
            self.assertFalse(await self.accepts(proxy, "alice", "wrong"))
            self.assertFalse(await self.accepts(proxy, "nobody", "wrong"))
            self.assertEqual(slow.call_count, 3)
        self.assertTrue(await self.accepts(proxy, "alice", "s3cret"))

    async def test_guesses_sent_all_at_once_are_limited_too(self):
        proxy = await self.start_proxy(
            users={"alice": Secret(hashed=hash_password("s3cret"))}
        )
        guesses = (self.accepts(proxy, "alice", f"guess{n}") for n in range(15))
        self.assertFalse(any(await asyncio.gather(*guesses)))
        details = [event.detail for event in proxy.events]
        self.assertEqual(details.count("wrong login"), 10)
        self.assertEqual(details.count("too many wrong logins"), 5)

    def test_unknown_users_take_as_long_and_never_match(self):
        self.assertFalse(NOBODY.matches_known(b""))
        started = time.perf_counter()
        self.assertFalse(NOBODY.matches(b""))
        self.assertGreater(time.perf_counter() - started, 0.005)
