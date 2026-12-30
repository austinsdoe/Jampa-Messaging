from model import Ledger, Receipts, Request, duration, break_even
import unittest
import decimal


class Contracts(unittest.TestCase):
    def test_equivalent_policy(self):
        observed = []
        for link in ["http", "smpp"]:
            l = Ledger()
            grant = {("school", "99901")}
            req = Request("school", "invoice1", "99901", link, 2)
            for r, result in [
                (req, "queued"),
                (req, "duplicate"),
                (Request("school", "invoice1", "99901", link), "conflict"),
                (Request("other", "invoice2", "99901", link), "blocked"),
            ]:
                self.assertEqual(l.submit(r, link, grant, ".05"), result)
            for s in ["queued", "uncertain"]:
                l.settle("school", "invoice1", s)
            self.assertEqual(l.billed, {})
            for _ in range(2):
                l.settle("school", "invoice1", "accepted")
            self.assertEqual(sum(l.billed.values()), decimal.Decimal(".10"))
            self.assertEqual(len(l.packets), 1)
            observed.append(l.billed)
        self.assertEqual(*observed)

    def test_wrong_route(self):
        l = Ledger()
        self.assertEqual(
            l.submit(
                Request("a", "b", "99901", "foreign"),
                "domestic",
                {("a", "99901")},
                ".03",
            ),
            "blocked",
        )
        self.assertFalse(l.packets)

    def test_reused_id(self):
        r = Receipts()
        for account in ["a", "b"]:
            r.link(account, "gw", "001", account, 3)
            for p in [3, 1, 1, 2] if account == "a" else [3, 1, 1]:
                r.receive(account, "gw", "001", p, "DELIVRD")
        self.assertEqual(r.result("a", "gw", "001"), "delivered")
        self.assertEqual(r.result("b", "gw", "001"), "incomplete")
        self.assertEqual(r.result("a", "gw", "1"), "unknown")

    def test_early_receipt(self):
        r = Receipts()
        r.receive("a", "gw", "123", 1, "DELIVRD")
        self.assertEqual(r.result("a", "gw", "123"), "unknown")
        r.link("a", "gw", "123", "taskA", 1)
        self.assertEqual(r.result("a", "gw", "123"), "delivered")
        r.link("a", "gw", "123", "taskB", 1)
        self.assertEqual(r.result("a", "gw", "123"), "review")

    def test_conflicting(self):
        r = Receipts()
        r.link("a", "gw", "123", "test", 1)
        r.receive("a", "gw", "123", 1, "UNDELIV")
        self.assertEqual(r.result("a", "gw", "123"), "failed")
        r.receive("a", "gw", "123", 1, "DELIVRD")
        self.assertEqual(r.result("a", "gw", "123"), "review")

    def test_traffic_budget(self):
        seconds = duration(600, 2, 5)
        self.assertEqual(seconds, 240)
        self.assertGreater(seconds, 180)
        self.assertEqual(break_even(20, ".004"), 5000)
        self.assertIsNone(break_even(20, "0"))


class Journal(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        import guard
        from cryptography.fernet import Fernet
        from pathlib import Path
        from unittest.mock import patch

        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        ctx = patch.dict(os.environ, ROOT_PATH=t.name, JAMPA_DB=t.name + "/db")
        ctx.start()
        self.addCleanup(ctx.stop)
        (Path(t.name) / "queue.key").write_bytes(Fernet.generate_key())
        guard.init()
        guard.ledger()

    def test_queue_roundtrip(self):
        import guard

        token = guard.seal("job1", "trial", b"FAKE_DATA")
        self.assertNotIn(b"FAKE_DATA", token)
        self.assertEqual(guard.unseal("job1", "trial", token), b"FAKE_DATA")
        with self.assertRaises(ValueError):
            guard.unseal("job2", "trial", token)
        with self.assertRaises(ValueError):
            guard.unseal("job1", "wrong", token)

    def test_receipt_ambiguity(self):
        import guard

        guard.receipt("trial", "007", "DELIVRD")
        guard.link("trial", "007", "a")
        self.assertEqual(guard.resolve("a"), "DELIVRD")
        guard.link("trial", "007", "b")
        self.assertEqual(guard.resolve("a"), "review")
        self.assertEqual(guard.resolve("b"), "review")

    def test_repeat_recovery(self):
        import guard
        import recover_events

        guard.receipt("trial", "400", "DELIVRD")
        guard.link("trial", "400", "a")
        self.assertTrue(recover_events.recover("a"))
        self.assertFalse(recover_events.ingest("a", "DELIVRD", "late"))
        with self.assertRaises(ValueError):
            recover_events.ingest("a", "UNDELIV", "late")
