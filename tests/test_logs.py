import logging
import unittest

from socks4mybox.logs import KEPT_PER_EVENT, MAX_MESSAGE, PRIVATE, LogBook, LogEntry


class LogBookTests(unittest.TestCase):
    def setUp(self):
        self.book = LogBook()
        self.log = self.logger("socks4mybox.server")

    def logger(self, name):
        logger = logging.Logger(name)
        logger.addHandler(self.book)
        return logger

    def test_severity_event_and_message(self):
        self.log.debug("not kept")
        self.log.info("connected to %r", "a\nb", extra={"event": "Connection opened"})
        self.log.warning("careful")
        self.logger("socks4mybox.agent").critical("bad")
        self.assertEqual(
            [(e.id, e.severity, e.event, e.message) for e in self.book.entries()],
            [
                (1, "info", "Connection opened", r"connected to 'a\nb'"),
                (2, "warning", "Proxy", "careful"),
                (3, "error", "Control center", "bad"),
            ],
        )

    def test_an_exception_without_its_traceback(self):
        try:
            raise ValueError("no")
        except ValueError:
            self.log.exception("failed")
        (entry,) = self.book.entries()
        self.assertEqual(entry.message, "failed: ValueError: no")

    def test_long_and_broken_text(self):
        self.log.info("x" * 10_000)
        self.log.info("a\udcffb", extra={"user": "\udcff"})
        long, broken = self.book.entries()
        self.assertEqual(len(long.message), MAX_MESSAGE + 1)
        self.assertEqual((broken.user, broken.message), ("?", "a?b"))

    def test_a_frequent_event_does_not_push_out_a_rare_one(self):
        self.log.error("rare", extra={"event": "Rare"})
        for number in range(KEPT_PER_EVENT + 5):
            self.log.info("%d", number)
        messages = [entry.message for entry in self.book.entries()]
        self.assertEqual(messages, ["rare", *map(str, range(5, KEPT_PER_EVENT + 5))])

    def test_what_was_saved_comes_before_what_is_new(self):
        self.log.info("new")
        saved = [LogEntry(7, "info", "Proxy", None, 1.0, "old")]
        self.book.restore(saved)
        self.log.info("newer")
        self.assertEqual(
            [(entry.id, entry.message) for entry in self.book.entries()],
            [(7, "old"), (8, "new"), (9, "newer")],
        )
        self.assertEqual([e.id for e in self.book.entries(after=7)], [8, 9])

    def test_the_preview_is_short_and_keeps_private_details_back(self):
        self.log.info("first")
        self.log.info("login failed for 'hunter2'", extra={"user": "hunter2", "private": True})
        self.log.info("last", extra={"user": "alice"})
        self.assertEqual(
            [(e.user, e.message) for e in self.book.preview(2)],
            [(None, PRIVATE), ("alice", "last")],
        )
        self.assertEqual([e.user for e in self.book.entries()], [None, "hunter2", "alice"])
