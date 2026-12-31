"""Offline financial acceptance against real PostgreSQL."""

import csv
import io
import unittest
from decimal import Decimal as D
import psycopg
from core.engine import Denied, lab
from core.spec import race, LR
from .spec import query, session_for, post
from . import money as m


class Finance(unittest.TestCase):
    def setUp(self):
        query("""truncate messages,receipts,backoff cascade;
        delete from finance_events where ref!='initial';delete from journal where ref!='demo-opening'""")
        self.core = lab("school")

    def bal(self, key="wallet", cc="USD"):
        with self.core.tx() as c:
            return m.book(c, cc)[key]

    def approve(self, op, key="request", **fields):
        with self.core.tx() as c:
            m.propose(c, key, "admin", op, fields, "Test approval")
            m.decide(c, key, "reviewer", "approve")

    def change(self, key="terms", **x):
        with self.core.tx() as c:
            t = m.terms(c)
        del t["expires"], t["version"]
        self.approve("terms", key, **dict(t, **x))

    def send(self, body="Hi", key="message"):
        j = self.core.submit(key, LR, body)
        a = self.core.begin(self.core.claim())
        return j, a["attempt"]

    def pay(self, ref="p", src="MTN MoMo", amount="15", result="confirmed", repeats=1):
        with self.core.tx() as c:
            r = m.pending(c, ref, "owner", src, "USD", amount, "Test")
            x, s = m.simulate(r, result, b"k")
            for _ in range(repeats):
                m.verify(c, r, x, s, b"k", "admin")

    def test_racing_reservations(self):
        def hold(i):
            try:
                with self.core.tx() as c:
                    m.reserve(c, str(i), "USD", D(7))
                return str(i)
            except Denied:
                return None

        won = list(filter(None, race(2, hold)))
        self.assertEqual(len(won), 1)
        with self.core.tx() as c:
            m.settle(c, won[0], D(6))
            m.invoice(
                c, won[0], "system", "USD", "sample", D(6), D(0), source="clearing"
            )
            m.reconcile(c)
        self.assertEqual(self.bal(), 4)
        self.assertEqual(self.bal("reserved"), 0)

    def test_payment_replay_and_refund(self):
        self.pay(repeats=5)
        self.assertEqual(self.bal(), 25)
        self.approve("refund", link="p")
        self.pay(repeats=5)
        self.assertEqual(self.bal(), 10)
        with self.assertRaises(Denied):
            self.approve("refund", "duplicate", link="p")

    def test_all_methods(self):
        for s in m.SOURCES:
            self.pay(s, s)
        self.assertEqual(self.bal(), 55)

    def test_provider_verification(self):
        with self.core.tx() as c:
            r = m.pending(c, "p", "owner", "Orange Money", "LRD", "1", "Bob")
            x, s = m.simulate(r, "confirmed", b"k")
            for field in x:
                y = dict(x, **{field: "incorrect"})
                with self.assertRaises(Denied):
                    m.verify(c, r, y, m.signature(y, b"k"), b"k", "admin")
            with self.assertRaises(Denied):
                m.verify(c, r, x, s, b"other", "admin")

    def test_pending_expiration(self):
        with self.core.tx() as c:
            m.pending(c, "p", "owner", "Bank", "USD", "1", "Test")
        query(
            "update finance_events set posted=now()-interval '31 minutes' where kind='pending'"
        )
        with self.core.tx() as c:
            m.maintenance(c)
            self.assertEqual(m.payment_state(c, "p"), "expired")
        with self.assertRaises(Denied):
            self.pay("p", "Bank", "1")

    def test_failed(self):
        self.pay(result="failed")
        with self.assertRaises(Denied):
            self.pay()
        self.assertEqual(self.bal(), 10)

    def test_dispute(self):
        self.pay()
        with self.core.tx() as c:
            m.dispute(c, "p", "owner", "wrong amount")
        self.assertEqual(self.bal("disputed"), 15)
        self.assertEqual(self.bal(), 10)
        self.approve("resolve", link="p")
        self.assertEqual(self.bal(), 25)

    def test_independent_review(self):
        self.pay()
        with self.assertRaises(Denied), self.core.tx() as c:
            m.propose(c, "a", "admin", "refund", dict(link="p"), "Mistake")
            m.decide(c, "a", "admin", "approve")

    def test_immutable(self):
        for sql in ("delete from journal", "update finance_events set actor='x'"):
            with (
                self.assertRaises(psycopg.errors.InsufficientPrivilege),
                self.core.tx() as c,
            ):
                c.execute(sql)

    def test_tenant(self):
        self.pay()
        with lab("overseas").tx() as c:
            self.assertFalse(m.get(c, "confirmed", "p"))
            self.assertEqual(m.book(c, "USD")["wallet"], 10)

    def test_precision(self):
        for x in ["NaN", "1e3", "0", "-1", "1.111", "Infinity", ""]:
            with self.assertRaises(Denied):
                m.number(x)
        self.assertEqual(m.rounded("1.005"), D("1.01"))

    def test_fx(self):
        with self.core.tx() as c:
            for _ in range(2):
                m.exchange(c, "x", "owner", "USD", "2", "initial")
            m.exchange(c, "y", "owner", "LRD", "190", "initial")
        self.assertEqual(self.bal(), 9)
        self.assertEqual(self.bal(cc="LRD"), 190)
        self.change(rate="200")
        with self.assertRaises(Denied), self.core.tx() as c:
            m.exchange(c, "z", "owner", "USD", "2", "initial")

    def test_expired_rate(self):
        self.change()
        query(
            """update finance_events set data=data||'{"expires":"2020-01-01T00:00:00+00:00"}'::jsonb where kind='terms' and ref='terms'"""
        )
        with self.assertRaises(Denied):
            self.send()

    def test_lrd(self):
        self.change(currency="LRD")
        with self.assertRaises(Denied):
            self.send()
        with self.core.tx() as c:
            m.exchange(c, "x", "owner", "USD", "2", "terms")
        j, a = self.send()
        self.core.finish(a, "accepted", "01")
        self.assertEqual(self.bal(cc="LRD"), D("376.20"))
        self.change("new", rate="200")
        with self.core.tx() as c:
            self.assertEqual(D(m.get(c, "invoice", j)["data"]["total"]), D("3.8"))

    def test_price_threshold(self):
        self.change(fee="0.003", commission="0")
        with self.core.tx() as c:
            q = m.quote(m.terms(c), ".037", ".05", 1000)
            self.assertEqual(q["net"], 50)
            self.assertEqual((q["fee"] + q["cost"]) * 1000, 40)
            with self.assertRaises(Denied):
                m.quote(m.terms(c), ".03700001", ".05", 1000)

    def test_postpaid(self):
        self.change(mode="postpaid", limit="75")
        for label, amount in [("Setup", "50"), ("Monthly service", "35")]:
            self.approve("service", label, label=label, currency="USD", amount=amount)
        self.assertEqual(self.bal("service"), 85)
        self.assertEqual(self.bal("sales"), 0)
        with self.assertRaises(Denied):
            self.send()
        self.pay(amount="75")
        with self.core.tx() as c:
            self.assertTrue(all(d["status"] == "paid" for d in m.documents(c)))

    def test_notes(self):
        self.change(tax="0.10")
        self.approve("service", "fee", label="Setup", currency="USD", amount="5")
        self.assertEqual(self.bal(), D("4.50"))
        self.approve("credit", "cn", currency="USD", link="fee", amount="3")
        self.approve("debit", "dn", currency="USD", link="fee", amount="1")
        self.assertEqual(self.bal(), D("6.70"))
        with self.assertRaises(Denied):
            self.approve("credit", "extra", currency="USD", link="fee", amount="3")

    def test_unknown(self):
        j, a = self.send()
        self.core.finish(a, "unknown")
        self.assertEqual(self.bal("reserved"), D(".02"))
        self.core.finish(a, "rejected")
        self.assertEqual(self.bal(), 10)

    def test_cancel(self):
        j = self.core.submit("x", LR, "Hello")
        self.core.cancel(j)
        self.assertEqual(self.bal(), 10)

    def test_partial(self):
        self.change(buyer="delivered")
        j, a = self.send("a" * 161)
        self.core.finish(a, "accepted", "001")
        self.core.receipt("school-local", "a", "001", 1, "delivered")
        self.assertEqual(self.bal("reserved"), D(".04"))
        self.core.receipt("school-local", "b", "001", 2, "failed")
        self.assertEqual(self.bal(), D("9.98"))
        self.assertEqual(self.bal("supplier"), D("-.02"))

    def test_submission(self):
        self.change(buyer="submitted")
        j, a = self.send()
        self.core.finish(a, "rejected")
        self.assertEqual(self.bal("sales"), D(".02"))
        self.assertEqual(self.bal("supplier"), 0)

    def test_once(self):
        j, a = self.send()
        for _ in range(3):
            self.core.finish(a, "accepted", "01")
            self.core.receipt("school-local", "event", "01", 1, "delivered")
            self.assertEqual(self.core.submit("message", LR, "Hi"), j)
        self.assertEqual(self.bal("margin"), D(".009"))
        self.assertEqual(self.bal("partner"), D(".001"))

    def test_reseller_limit(self):
        self.change(quota="1")
        with self.assertRaises(Denied):
            self.send("a" * 161)

    def test_supplier_file(self):
        j, a = self.send()
        self.core.finish(a, "accepted", "01")
        with self.core.tx() as c:
            x = m.supplier(c)[0]
            buf = io.StringIO()
            w = csv.DictWriter(buf, m.FIELDS)
            w.writeheader()
            w.writerows([dict(x, price="99"), dict(x, reference="unknown"), x, x])
            for _ in range(2):
                m.ingest(c, buf.getvalue().encode(), "admin")
            self.assertEqual(
                {v["data"]["issue"] for v in m.outstanding(c)},
                {"duplicate", "mismatch", "unmatched"},
            )
            self.assertEqual(len(m.feed(c, "matched")), 1)

    def test_variance(self):
        j, a = self.send()
        self.core.finish(a, "accepted", "01")
        with self.core.tx() as c:
            m.maintenance(c)
            ref = m.outstanding(c)[0]["ref"]
        with self.assertRaises(Denied):
            self.approve("close", "close", link="2025-01")
        self.approve("clear", link=ref)
        self.approve("close", "close", link="2025-01")
        self.approve("reopen", "reopen", link="2025-01")

    def test_access(self):
        for role in ("developer", "support", "operator", "analyst", "approver"):
            user = session_for(role)
            self.assertEqual(user.get("/billing?export=csv").status_code, 403)
            self.assertEqual(post(user, "money_fund").status_code, 403)
        self.assertEqual(post(session_for("finance"), "money_decide").status_code, 403)
        self.assertEqual(
            session_for("owner").get("/billing?export=supplier").status_code, 403
        )

    def test_docs(self):
        self.pay()
        self.approve("service", "fee", currency="USD", amount="3", label="Setup")
        for path in ["receipt&ref=p", "invoice&ref=fee", "statement"]:
            u = "/billing?export=" + path
            self.assertTrue(session_for("finance").get(u).data.startswith(b"%PDF"))
            if path != "statement":
                self.assertEqual(session_for("atlantic").get(u).status_code, 404)

    def test_no_roundtrip_gain(self):
        with self.core.tx() as c:
            m.exchange(c, "a", "owner", "USD", "1", "initial")
            with self.assertRaises(Denied):
                m.exchange(c, "b", "owner", "LRD", "0.95", "initial")
            m.exchange(c, "c", "owner", "LRD", "1.91", "initial")
            m.exchange(c, "d", "owner", "USD", "0.01", "initial")
        self.assertLessEqual(self.bal(cc="LRD"), 190)

    def test_split_tax(self):
        self.change(tax="0.10")
        self.approve("service", "fee", label="Setup", currency="USD", amount="0.10")
        for k in ["a", "b"]:
            self.approve("credit", k, currency="USD", link="fee", amount="0.05")
        self.assertEqual(self.bal("tax"), 0)
        self.assertEqual(self.bal(), 10)

    def test_partner_cap(self):
        self.change(cap="0.06")
        self.core.submit("lr", LR, "A")
        with self.assertRaises(Denied):
            lab("overseas").submit("us", LR, "B")

    def test_settlement(self):
        self.change(commission="0.25")
        for k in ["a", "b"]:
            j, a = self.send(key=k)
            self.core.finish(a, "accepted", k)
        self.approve("settle", currency="USD", amount="0.01")
        self.assertEqual(self.bal("partner"), 0)
        with self.assertRaises(Denied):
            self.approve("settle", "excess", currency="USD", amount="0.01")

    def test_reconciliation_drift(self):
        self.pay()
        query("update journal set amount=14 where ref='paid:p'")
        with self.core.tx() as c:
            m.reconcile(c)
            self.assertEqual(m.outstanding(c)[0]["data"]["issue"], "journal mismatch")

    def test_overdue(self):
        self.change(mode="postpaid", limit="100")
        self.approve("service", "fee", label="Setup", currency="USD", amount="20")
        query(
            """update finance_events set data=data||'{"due":"2020-01-01"}'::jsonb where kind='invoice'"""
        )
        with self.core.tx() as c:
            m.maintenance(c)
            self.assertTrue(m.get(c, "overdue", "fee"))
        with self.assertRaises(Denied):
            self.send()
        self.pay()
        self.send()

    def test_concurrent_confirmations(self):
        def retry(_):
            self.pay()

        race(8, retry)
        self.assertEqual(self.bal(), 25)

    def test_capped_prepayment_rollback(self):
        with self.core.tx() as c:
            m.reserve(c, "external", "USD", D(10))
        with self.assertRaises(Denied):
            self.send()
        self.assertEqual(query("select count(*) from messages"), 0)
        self.assertEqual(query("select count(*) from outbox"), 0)

    def test_stale_terms(self):
        self.change(rate="191")
        with self.core.tx() as c:
            m.propose(
                c,
                "r",
                "admin",
                "service",
                dict(currency="USD", label="Setup", amount="2"),
                "trial",
            )
        self.change("next", tax="0.05")
        with self.assertRaises(Denied), self.core.tx() as c:
            m.decide(c, "r", "reviewer", "approve")
        self.assertEqual(self.bal(), 10)

    def test_import_invalid(self):
        for x in [
            b"",
            b"junk",
            b"\xff",
            b"reference,route,timestamp,segments,price,currency,tax\na,b",
        ]:
            with self.assertRaises(Denied), self.core.tx() as c:
                m.ingest(c, x, "admin")

    def test_rejected_fee(self):
        with self.core.tx() as c:
            for _ in range(2):
                m.propose(
                    c,
                    "r",
                    "admin",
                    "service",
                    dict(currency="USD", label="Setup", amount="2"),
                    "trial",
                )
            m.decide(c, "r", "reviewer", "reject")
        self.assertEqual(self.bal(), 10)
        with self.assertRaises(Denied), self.core.tx() as c:
            m.decide(c, "r", "admin", "approve")

    def test_postpaid_no_borrowed_fx(self):
        self.change(mode="postpaid", limit="100")
        with self.assertRaises(Denied), self.core.tx() as c:
            m.exchange(c, "x", "owner", "USD", "20", "terms")

    def test_disputed_refund(self):
        self.pay()
        with self.core.tx() as c:
            m.dispute(c, "p", "owner", "wrong amount")
        self.approve("refund", link="p")
        self.assertEqual(self.bal("disputed"), 0)
        self.assertEqual(self.bal(), 10)

    def test_supplier_late(self):
        j, a = self.send()
        self.core.finish(a, "accepted", "ref")
        query("update attempts set started=now()-interval '3 days'")
        with self.core.tx() as c:
            buf = io.StringIO()
            w = csv.DictWriter(buf, m.FIELDS)
            w.writeheader()
            w.writerows(m.supplier(c))
            m.ingest(c, buf.getvalue().encode(), "admin")
            self.assertEqual(m.outstanding(c)[0]["data"]["issue"], "late")

    def test_backdating_blocked(self):
        with self.core.tx() as c:
            x = c.execute("""insert into journal(ref,currency,debit,credit,amount,actor,posted)
            values('x','USD','a','b',1,'fixture','2000-01-01') returning posted""").fetchone()
            self.assertEqual(x["posted"].date(), m.now().date())

    def test_concurrent_parent_limit(self):
        self.change(cap="0.06")

        def place(i):
            try:
                lab(("school", "overseas")[i]).submit("try", LR, "Hi")
                return True
            except Denied:
                return False

        self.assertEqual(sum(race(2, place)), 1)

    def test_foreign_payment(self):
        with self.core.tx() as c:
            r = m.pending(c, "p", "owner", "Bank", "USD", "5", "Test")
        evidence, sig = m.simulate(r, "confirmed", b"x")
        with self.assertRaises(Denied), lab("overseas").tx() as c:
            m.verify(c, r, evidence, sig, b"x", "admin")

    def test_poisoned_quote(self):
        u = session_for("owner")
        self.assertEqual(
            post(u, "draft", title="Test", body="Hello", phone=[LR]).status_code, 302
        )
        ref = str(query("select id from drafts order by created desc limit 1"))
        self.assertEqual(post(u, "submit", id=ref).status_code, 302)
        self.assertEqual(
            post(session_for("approver"), "approve", id=ref).status_code, 302
        )
        self.change(markup="0.50")
        self.assertEqual(post(u, "simulate", id=ref).status_code, 400)
        self.assertEqual(self.bal(), 10)
