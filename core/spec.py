import concurrent.futures
import unittest
from unittest.mock import patch

import psycopg

from .engine import Denied, first, lab, plan
from .fixture import admin

LR = "+231000000001"
US = "+12025550123"


def race(n, f):
    with concurrent.futures.ThreadPoolExecutor(10) as pool:
        return list(pool.map(f, range(n)))


class Tests(unittest.TestCase):
    def setUp(self):
        self.a = lab("school")
        self.b = lab("overseas")
        with admin() as db:
            db.execute("truncate messages,receipts,backoff cascade")
            db.execute(
                "update tenants set enabled=true,revision=1,cap=100,daily_parts=20000,tps=5000"
            )
            db.execute(
                "update permissions set suppressed=false,valid_until=now()+interval '1 day'"
            )
            db.execute("update capacity set per_second=1000,destination_per_second=500")
            db.execute(
                "update routes set healthy=true,approved=true,valid_until=now()+interval '1 day'"
            )

    def send(self, key="k", **kwargs):
        return self.a.submit(key, LR, "Hello", **kwargs)

    def sql(self, s):
        with admin() as db:
            cur = db.execute(s)
            if cur.description:
                return cur.fetchone()[0]

    def test_lifecycle(self):
        j = self.send()
        self.assertEqual(self.a.get(j)["state"], "queued")
        a = self.a.begin(self.a.claim())
        self.a.finish(a["attempt"], "accepted", "0001")
        self.assertEqual(
            self.a.receipt("school-local", "a", "0001", 1, "delivered"), "applied"
        )
        self.assertEqual(self.a.get(j)["state"], "delivered")

    def test_isolation(self):
        j = self.send()
        self.assertIsNone(self.b.get(j))
        with self.b.tx() as c:
            for table in ("messages", "parts", "history", "outbox", "exposure"):
                self.assertEqual(first(c, "select count(*) as n from " + table)["n"], 0)
            self.assertEqual(
                c.execute(
                    "update messages set state='cancelled' where id=%s", (j,)
                ).rowcount,
                0,
            )
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), self.b.tx() as c:
            c.execute("insert into history(tenant,event) values('school','forged')")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), self.b.tx() as c:
            c.execute("set role school")
        self.assertEqual(self.a.get(j)["state"], "queued")

    def test_history(self):
        self.send()
        for query in (
            "delete from history",
            "update history set event='x'",
            "update tenants set cap=100000",
            "update routes set approved=true",
            "update messages set payload='x'",
        ):
            with (
                self.assertRaises(psycopg.errors.InsufficientPrivilege),
                self.a.tx() as c,
            ):
                c.execute(query)

    def test_rollback(self):
        with (
            patch("core.engine.audit", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            self.send()
        for table in ("messages", "parts", "history", "outbox", "exposure"):
            self.assertEqual(self.sql("select count(*) from " + table), 0)
        self.send()

    def test_corridors(self):
        for tenant, dst, route in (
            (self.a, LR, "local"),
            (self.b, LR, "in"),
            (self.a, US, "out"),
        ):
            j = tenant.submit("k" + dst[1:], dst, "Hello")
            self.assertEqual(tenant.get(j)["route"], route)

    def test_no_laundering(self):
        self.sql("update routes set approved=false where code='in'")
        with self.assertRaises(Denied):
            self.b.submit("k", LR, "Hello")

    def test_failover(self):
        j = self.send()
        self.sql("update routes set healthy=false where code='local'")
        self.assertIsNone(self.a.begin(self.a.claim()))
        self.assertEqual(self.a.get(j)["state"], "held")
        self.assertEqual(self.a.get(self.send("next"))["route"], "backup")

    def test_suspended(self):
        jobs = [self.send(str(i)) for i in range(10)]
        other = self.b.submit("k", LR, "Hello")
        self.sql("update tenants set enabled=false where tenant='school'")
        for _ in jobs:
            self.assertIsNone(self.a.begin(self.a.claim()))
        self.assertEqual(self.sql("select count(*) from attempts"), 0)
        self.assertEqual(self.b.begin(self.b.claim())["job"], other)
        with self.assertRaises(Denied):
            self.send("new")

    def test_grant(self):
        self.send()
        self.sql("update permissions set suppressed=true")
        self.assertIsNone(self.a.begin(self.a.claim()))
        with self.assertRaises(Denied):
            self.send("new")

    def test_expired(self):
        j = self.send()
        self.sql("update messages set expires=now()")
        self.assertIsNone(self.a.begin(self.a.claim()))
        self.assertEqual(self.a.get(j)["state"], "expired")

    def test_revoke_corridor(self):
        j = self.b.submit("foreign", LR, "Hello")
        self.sql("update routes set valid_until=now() where code='in'")
        self.assertIsNone(self.b.begin(self.b.claim()))
        self.assertEqual(self.b.get(j)["state"], "held")

    def test_bad_inputs(self):
        for opts in [
            dict(ttl=-1),
            dict(adapter="live"),
            dict(max_cost="NaN"),
            dict(max_cost="0.01"),
            dict(sender="OTHER"),
            dict(template="bad"),
            dict(purpose="marketing"),
        ]:
            with self.assertRaises(Denied):
                self.send(**opts)
        with self.assertRaises(Denied):
            self.a.submit("k", "+231999999999", "text")

    def test_same_key(self):
        self.assertEqual(len(set(race(40, lambda _: self.send()))), 1)
        with self.assertRaisesRegex(Denied, "idempotency_conflict"):
            self.a.submit("k", LR, "Changed")
        self.assertEqual(self.sql("select count(*) from exposure"), 1)

    def test_budget(self):
        self.sql("update tenants set cap=0.10")

        def submit(i):
            try:
                return self.send(str(i))
            except Denied:
                return None

        self.assertEqual(sum(bool(x) for x in race(32, submit)), 5)
        self.assertEqual(
            str(self.sql("select sum(amount) from exposure")), "0.10000000"
        )

    def test_claim(self):
        self.send()
        self.assertEqual(sum(bool(x) for x in race(20, lambda _: self.a.claim())), 1)

    def test_fence(self):
        self.send()
        old = self.a.claim()
        self.sql("update outbox set lease_until=now()")
        new = self.a.claim()
        with self.assertRaisesRegex(Denied, "stale_lease"):
            self.a.begin(old)
        self.assertTrue(self.a.begin(new))
        self.assertIsNone(self.a.claim())

    def test_uncertainty(self):
        j = self.send()
        a = self.a.begin(self.a.claim())["attempt"]
        self.assertEqual(self.a.recover(0), 1)
        self.assertEqual(self.a.get(j)["state"], "unknown")
        self.assertIsNone(self.a.claim())
        with self.assertRaises(Denied):
            self.a.finish(a, "temporary")
        self.a.finish(a, "accepted", "late")
        self.assertEqual(
            self.sql("select count(*) from review where closed is null"), 0
        )

    def test_retry(self):
        j = self.send(ttl=3600)
        for i in range(4):
            a = self.a.begin(self.a.claim())["attempt"]
            self.a.finish(a, "temporary", backoff=25)
            self.assertIsNone(self.a.claim())
            if i == 0:
                self.assertGreater(
                    self.sql("select extract(epoch from due-now()) from outbox"), 20
                )
            self.sql("update outbox set due=now()")
            self.sql("update backoff set resume_at=now()")
        self.assertEqual(self.a.get(j)["state"], "rejected")
        self.assertEqual(
            self.sql("select count(*) from exposure where status='released'"), 1
        )

    def test_rejected(self):
        j = self.send()
        self.a.finish(self.a.begin(self.a.claim())["attempt"], "rejected")
        self.assertIsNone(self.a.claim())
        self.assertEqual(self.a.get(j)["state"], "rejected")

    def test_parts(self):
        j = self.a.submit("k", LR, "a" * 161)
        self.assertEqual(
            self.a.receipt("school-local", "early", "003", 2, "delivered"), "unmatched"
        )
        a = self.a.begin(self.a.claim())["attempt"]
        self.a.finish(a, "accepted", "003")
        self.assertEqual(self.a.get(j)["state"], "partial")
        self.assertEqual(
            self.a.receipt("school-local", "early", "003", 2, "delivered"), "applied"
        )
        self.assertEqual(
            self.a.receipt("school-local", "bad", "003", 2, "failed"), "review"
        )
        self.assertEqual(
            self.a.receipt("wrong", "other", "003", 1, "delivered"), "unmatched"
        )
        self.assertEqual(self.a.get(j)["state"], "partial")
        self.a.receipt("school-local", "later", "003", 1, "delivered")
        self.assertEqual(self.a.get(j)["state"], "delivered")

    def test_encoding(self):
        for text, parts in [
            ("a" * 160, [160]),
            ("a" * 161, [153, 8]),
            ("漢" * 71, [67, 4]),
            ("^" * 81, [152, 10]),
        ]:
            self.assertEqual(plan(text)[1], parts)
        for text in ("漢" * 202, "a" * 460, "", "😀"):
            with self.assertRaises(Denied):
                plan(text)

    def test_backoff(self):
        self.send()
        self.send("another")
        a = self.a.begin(self.a.claim())
        self.a.finish(a["attempt"], "temporary", backoff=60)
        self.assertIsNone(self.a.begin(self.a.claim()))
        self.assertEqual(self.sql("select count(*) from attempts"), 1)

    def test_per_destination_cap(self):
        self.sql("update capacity set destination_per_second=1")
        self.send()
        self.send("another")
        self.assertTrue(self.a.begin(self.a.claim()))
        self.assertIsNone(self.a.begin(self.a.claim()))
        self.assertEqual(self.sql("select count(*) from attempts"), 1)

    def test_per_provider_cap(self):
        self.sql("update capacity set per_second=1")
        self.send()
        self.a.submit("two", "+231000000002", "Hello")
        self.assertTrue(self.a.begin(self.a.claim()))
        self.assertIsNone(self.a.begin(self.a.claim()))

    def test_cancel(self):
        j = self.send()
        lease = self.a.claim()
        self.a.cancel(j)
        self.a.cancel(j)
        with self.assertRaises(Denied):
            self.a.begin(lease)
        self.assertEqual(self.a.get(j)["state"], "cancelled")
        self.assertEqual(
            self.sql("select count(*) from exposure where status='released'"), 1
        )

    def test_old_revision(self):
        j = self.send()
        self.sql("update tenants set enabled=false")
        self.sql("update tenants set enabled=true")
        self.assertIsNone(self.a.begin(self.a.claim()))
        self.assertEqual(self.a.get(j)["state"], "held")

    def test_quota(self):
        self.sql("update tenants set daily_parts=1")
        with self.assertRaisesRegex(Denied, "limit"):
            self.a.submit("long", LR, "a" * 161)

    def test_ciphertext(self):
        self.send()
        self.assertNotIn(b"Hello", bytes(self.sql("select payload from messages")))

    def test_gateway_status(self):
        j = self.send()
        a = self.a.begin(self.a.claim())
        self.a.finish(a["attempt"], "gateway_queued", "gwid")
        self.assertEqual(self.a.get(j)["state"], "gateway_queued")
        with self.assertRaises(Denied):
            self.a.cancel(j)
        self.assertEqual(self.sql("select status from exposure"), "reserved")
        self.a.finish(a["attempt"], "unknown")
        self.a.finish(a["attempt"], "accepted", "opaque")
        self.a.finish(a["attempt"], "accepted", "opaque")
        self.assertEqual(
            self.sql("select count(*) from exposure where status='committed'"), 1
        )

    def test_duplicate_receipt(self):
        j = self.send()
        self.a.finish(self.a.begin(self.a.claim())["attempt"], "accepted", "001")
        self.assertEqual(
            set(
                race(
                    15,
                    lambda _: self.a.receipt(
                        "school-local", "e", "001", 1, "delivered"
                    ),
                )
            ),
            {"applied"},
        )
        self.assertEqual(self.sql("select count(*) from receipts"), 1)
        self.assertEqual(self.a.get(j)["state"], "delivered")
        with self.assertRaisesRegex(Denied, "event_conflict"):
            self.a.receipt("school-local", "e", "001", 1, "failed")

    def test_fair_cycle(self):
        from .worker import cycle

        self.send("first")
        self.send("second")
        self.b.submit("first", LR, "test")
        self.assertTrue(all(cycle([self.a, self.b])))
        self.assertEqual(
            self.sql("select count(*) from messages where state='accepted'"), 2
        )
        self.assertEqual(self.sql("select count(*) from outbox"), 1)

    def test_international_ledger(self):
        j = self.b.submit("a", LR, "Hello")
        self.assertEqual(str(self.b.get(j)["ceiling"]), "0.06000000")
        with self.assertRaises(psycopg.errors.RaiseException):
            self.sql("update tenants set currency='LRD'")

    def test_cross_tenant_receipt(self):
        j = self.send()
        a = self.a.begin(self.a.claim())
        self.a.finish(a["attempt"], "accepted", "999")
        self.assertEqual(
            self.b.receipt("school-local", "e", "999", 1, "delivered"), "unmatched"
        )
        self.assertEqual(self.a.get(j)["state"], "accepted")
        with self.assertRaises(Denied):
            self.b.finish(a["attempt"], "rejected")

    def test_route_disallowed_after_rate_change(self):
        j = self.send()
        self.sql("update routes set buy=.018 where code='local'")
        try:
            self.assertIsNone(self.a.begin(self.a.claim()))
            self.assertEqual(self.a.get(j)["state"], "held")
        finally:
            self.sql("update routes set buy=.01 where code='local'")

    def test_corrupt_envelope(self):
        j = self.send()
        self.sql("update messages set payload=decode('00','hex')")
        self.assertIsNone(self.a.begin(self.a.claim()))
        self.assertEqual(self.a.get(j)["state"], "held")
        self.assertEqual(self.sql("select count(*) from attempts"), 0)

    def test_reference_collision(self):
        first_job = self.send()
        self.a.finish(self.a.begin(self.a.claim())["attempt"], "accepted", "collision")
        second_job = self.send("other")
        self.a.finish(self.a.begin(self.a.claim())["attempt"], "accepted", "collision")
        self.assertEqual(self.a.get(second_job)["state"], "unknown")
        self.assertEqual(
            self.a.receipt("school-local", "conflict", "collision", 1, "delivered"),
            "review",
        )
        self.assertEqual(self.a.get(first_job)["state"], "accepted")
        self.assertIsNone(self.a.claim())

    def test_elapsed_during_deferral(self):
        j = self.send()
        self.a.finish(self.a.begin(self.a.claim())["attempt"], "temporary")
        self.sql("update messages set expires=now()")
        self.assertIsNone(self.a.begin(self.a.claim()))
        self.assertEqual(self.a.get(j)["state"], "expired")
