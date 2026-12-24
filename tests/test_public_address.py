"""Looking up the address the internet sees this machine at."""

import io
import unittest
from unittest import mock

from socks4mybox import public_address
from socks4mybox.public_address import PublicAddress


def answering(*answers):
    """An opener whose services answer with ``answers``, in order.

    Once the last one is reached, every service after it answers the same.
    """
    left = list(answers)

    def open_one(request, timeout=None):
        answer = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer.encode())

    return mock.Mock(open=mock.Mock(side_effect=open_one))


class PublicAddressTestCase(unittest.IsolatedAsyncioTestCase):
    def opener(self, *answers):
        opener = answering(*answers)
        patch = mock.patch.object(
            public_address.urllib.request, "build_opener", lambda *a: opener
        )
        patch.start()
        self.addCleanup(patch.stop)

    async def test_the_address_is_asked_of_a_service(self):
        self.opener("  203.0.113.7\n")
        address, asked = await PublicAddress(("https://one",)).get()
        self.assertEqual(address, "203.0.113.7")
        self.assertGreater(asked, 0)

    async def test_an_answer_is_kept_until_it_is_asked_for_again(self):
        self.opener("203.0.113.7", "203.0.113.8")
        finder = PublicAddress(("https://one",))
        self.assertEqual((await finder.get())[0], "203.0.113.7")
        self.assertEqual((await finder.get())[0], "203.0.113.7")
        self.assertEqual((await finder.get(again=True))[0], "203.0.113.8")

    async def test_the_next_service_answers_when_the_first_does_not(self):
        self.opener(OSError("no route"), "2001:db8::1")
        finder = PublicAddress(("https://one", "https://two"))
        self.assertEqual((await finder.get())[0], "2001:db8::1")

    async def test_an_answer_that_is_no_address_counts_as_a_failure(self):
        self.opener("<html>sorry</html>", OSError("refused"))
        with self.assertRaises(OSError):
            await PublicAddress(("https://one", "https://two")).get()

    async def test_nothing_is_kept_when_no_service_answers(self):
        self.opener(OSError("no route"), "203.0.113.7")
        finder = PublicAddress(("https://one",))
        with self.assertRaises(OSError):
            await finder.get()
        self.assertEqual((await finder.get())[0], "203.0.113.7")

    async def test_a_failure_is_not_tried_again_at_once_in_the_background(self):
        self.opener(OSError("no route"), "203.0.113.7")
        finder = PublicAddress(("https://one",))
        self.addCleanup(finder.stop)
        for _ in range(5):
            finder.keep_fresh()
            await finder._in_background
        self.assertEqual(finder.known, "")
        self.assertTrue(finder.failed)
        # But the operator can.
        self.assertEqual((await finder.get(again=True))[0], "203.0.113.7")
        self.assertFalse(finder.failed)


if __name__ == "__main__":
    unittest.main()
