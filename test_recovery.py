import concurrent.futures
import os
import tempfile
import unittest
from unittest.mock import patch

import guard
import recovery as r


class Recovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ, JAMPA_DB=temp.name + "/db"))
        guard.init()
        guard.ledger()
        r.init()
        guard.grant(["9991"])
        self.assertTrue(guard.claim("job", "9991"))

    def row(self, sql):
        with guard.db() as c:
            return c.execute(sql).fetchone()

    def test_retry_only_after_fence(self):
        r.recover()
        self.assertFalse(guard.claim("job", "9991"))
        r.recover(True)
        self.assertFalse(r.peer_record(b"00001", "9991", "ESME_ROK", "3"))
        self.assertTrue(guard.claim("job", "9991"))
        self.assertTrue(r.peer_record(b"00002", "9991", "ESME_ROK", "4"))
        self.assertFalse(r.peer_record(b"00002", "9991", "ESME_ROK", "4"))
        r.recover(True)
        r.recover(True)
        self.assertFalse(guard.claim("job", "9991"))
        self.assertEqual(self.row("select status from attempts"), ("ESME_ROK",))
        self.assertEqual(self.row("select count(*) from repairs"), (2,))

    def test_fence_race(self):
        with concurrent.futures.ThreadPoolExecutor(2) as p:
            write = p.submit(r.peer_record, b"00001", "9991", "ESME_ROK", "1")
            p.submit(r.recover, True).result()
            self.assertEqual(guard.claim("job", "9991"), not write.result())

    def test_no_evidence(self):
        guard.mark("job", "uncertain")
        r.recover()
        self.assertEqual(self.row("select status from attempts"), ("review",))
        self.assertFalse(guard.claim("job", "9991"))

    def test_revoked_before_restart(self):
        guard.block("9991", "revoked")
        r.recover(True)
        self.assertFalse(guard.claim("job", "9991"))
        self.assertEqual(self.row("select status from attempts"), ("revoked",))

    def test_multipart_hold(self):
        from types import SimpleNamespace

        r.ticket("job", SimpleNamespace(nextPdu=object()))
        r.recover(True)
        self.assertEqual(self.row("select status from attempts"), ("review",))

    def test_rejected_recovered(self):
        self.assertTrue(r.peer_record(b"00001", "9991", "ESME_RTHROTTLED", "1"))
        r.recover(True)
        self.assertEqual(self.row("select status from attempts"), ("ESME_RTHROTTLED",))
        self.assertFalse(guard.claim("job", "9991"))

    def test_keys(self):
        with concurrent.futures.ThreadPoolExecutor(8) as p:
            results = list(p.map(lambda _: r.reserve("a", b"key", {}), range(40)))
        self.assertEqual(results.count(None), 1)
        self.assertEqual(results.count(False), 39)
        r.finish("a", b"key", "j")
        self.assertEqual(r.reserve("a", b"key", {}), "j")
        self.assertFalse(r.reserve("a", b"key", {"new": 1}))
        self.assertIsNone(r.reserve("b", b"key", {}))
        self.assertFalse(r.reserve("a", b"bad key", {}))

    def setup_receipt(self, level=3):
        r.subscribe("job", level, "POST")
        guard.receipt("trial", "1", "DELIVRD")
        guard.receipt("trial", "1", "DELIVRD")
        guard.link("trial", "1", "job")
        guard.mark("job", "ESME_ROK")

    def test_lost_ack_and_restart(self):
        self.setup_receipt()
        seen = []

        def transport(method, event):
            seen.append(r.consume(event["id"], event["level"], event["message_status"]))
            if len(seen) == 1:
                raise RuntimeError("process stopped after receipt")
            return True

        with self.assertRaises(RuntimeError):
            r.pump(transport)
        r.init()
        for _ in range(4):
            r.pump(transport)
        self.assertEqual(seen, [True, False, True])
        self.assertEqual(
            self.row("select count(*) from outbox where state='acked'"), (2,)
        )

    def test_callback_budget(self):
        self.setup_receipt(2)
        for _ in range(10):
            r.pump(lambda *args: False)
            with guard.db() as c:
                c.execute("update outbox set due=0")
        self.assertEqual(self.row("select tries,state from outbox"), (8, "review"))

    def test_conflict(self):
        self.setup_receipt(2)
        guard.receipt("trial", "1", "UNDELIV")
        r.pump(lambda *_: self.fail())
        self.assertEqual(self.row("select state from outbox"), ("review",))

    def test_reused_peer_id(self):
        self.setup_receipt(2)
        guard.link("trial", "1", "other")
        r.pump(lambda *_: self.fail())
        self.assertEqual(self.row("select state from outbox"), ("review",))

    def test_no_unrequested_callback(self):
        guard.mark("job", "ESME_ROK")
        r.pump(lambda *_: self.fail())
        self.assertIsNone(self.row("select * from outbox"))

    def test_http_ownership(self):
        guard.link("trial", "123", "job")
        self.assertFalse(r.http_receipt("trial", "123"))
        r.subscribe("job", 2, "POST")
        self.assertTrue(r.http_receipt("trial", b"123"))
        self.assertFalse(r.http_receipt("other", "123"))

    def test_partial_receipt_cannot_confirm_multipart(self):
        from types import SimpleNamespace

        r.ticket("job", SimpleNamespace(nextPdu=object()))
        self.setup_receipt(2)
        r.pump(lambda *_: self.fail())
        self.assertEqual(self.row("select state from outbox"), ("review",))

    def test_peer_restart_with_unacknowledged_receipts(self):
        self.assertTrue(
            r.peer_record(b"00001", "9991", "ESME_ROK", "8", (b"demo", "duplicate"))
        )
        r.init()
        with patch("recovery.time.time", return_value=10**10):
            self.assertEqual(len(r.pending()), 2)
            r.peer_ack("8", 0)
            self.assertEqual(r.pending(), [("8", 1, b"demo", b"9991", "DELIVRD")])
            r.peer_ack("8", 1)
            self.assertEqual(r.pending(), [])

    def test_fenced_ticket_cannot_generate_receipt(self):
        r.recover(True)
        self.assertFalse(
            r.peer_record(b"00001", "9991", "ESME_ROK", "9", (b"demo", "delay"))
        )
        self.assertEqual(self.row("select count(*) from peer_pending"), (0,))
