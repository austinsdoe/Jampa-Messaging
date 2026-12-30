import os
import tempfile
import unittest
import struct
import concurrent.futures
import sqlite3
import guard
import carrier


class Logic(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        old = os.environ.get("JAMPA_DB")
        self.addCleanup(
            lambda: (
                os.environ.__setitem__("JAMPA_DB", old)
                if old
                else os.environ.pop("JAMPA_DB", None)
            )
        )
        os.environ["JAMPA_DB"] = t.name + "/db"
        guard.init()

    def test_race(self):
        guard.grant(["9991"])
        with concurrent.futures.ThreadPoolExecutor(10) as p:
            self.assertEqual(
                sum(p.map(lambda _: guard.claim("same", "9991"), range(50))), 1
            )

    def test_unknown_preserved(self):
        guard.grant(["9991"])
        self.assertTrue(guard.claim("a", "9991"))
        guard.mark("a", "uncertain")
        guard.init()
        self.assertFalse(guard.claim("a", "9991"))
        guard.mark("a", "replayed")
        with guard.db() as db:
            self.assertEqual(
                db.execute("select status from attempts").fetchone()[0], "uncertain"
            )

    def test_default_deny(self):
        self.assertFalse(guard.claim("a", "9991"))

    def test_non_lab_denied(self):
        guard.grant(["0000"])
        self.assertFalse(guard.claim("a", "0000"))

    def test_expired(self):
        guard.grant(["9991"], -1)
        self.assertFalse(guard.claim("a", "9991"))

    def test_restart_backup(self):
        guard.grant(["9991"])
        guard.claim("a", "9991")
        guard.block("9991", "stop")
        backup = os.environ["JAMPA_DB"] + "2"
        with guard.db() as c:
            to = sqlite3.connect(backup)
            c.backup(to)
            to.close()
        os.environ["JAMPA_DB"] = backup
        self.assertFalse(guard.claim("a", "9991"))
        self.assertFalse(guard.claim("b", "9991"))

    def test_guard_store_unavailable(self):
        os.environ["JAMPA_DB"] += "/bad"
        with self.assertRaises(sqlite3.Error):
            guard.claim("a", "9991")

    def test_stop_and_resume(self):
        guard.grant(["9991", "9992"])
        guard.block("*", "stop")
        self.assertFalse(guard.claim("a", "9991"))
        guard.block("*", None)
        guard.block("9992", "revoked")
        self.assertTrue(guard.claim("b", "9991"))
        self.assertFalse(guard.claim("c", "9992"))

    def test_frame(self):
        self.assertEqual(
            struct.unpack("!IIII", carrier.frame(21, 101)), (16, 21, 0, 101)
        )

    def test_receipt(self):
        src, dst, esm, _, _, msg = carrier.fields(
            carrier.receipt(b"JAMPA", b"9991", "123", "UNDELIV")
        )
        self.assertEqual((src, dst, esm), (b"9991", b"JAMPA", 4))
        self.assertIn(b"id:123", msg)
        self.assertIn(b"UNDELIV", msg)

    def test_bad_payload(self):
        with self.assertRaises(ValueError):
            carrier.fields(b"bad")


if __name__ == "__main__":
    unittest.main()
