"""Isolated PostgreSQL and HTTP tests with synthetic fixtures only."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import psycopg
from core.engine import Denied, lab, first
from . import developer as d, studio, risk
from .app import app
from .api_spec import NOTICE
from .spec import session_for, post, query, login, LR


class Safety(unittest.TestCase):
    def setUp(self):
        query("""truncate safety_cases,safety_log,safety_changes,desk.signals,api_keys,api_retry,api_log,api_quotes,subscriptions,deliveries,
        messages,inbox_sms,optouts cascade;
        update desk.members set failures=0,locked_until=null,last_step=-1,active=true;
        update permissions set suppressed=false;
        update protection set frozen=false,revision=1,daily=100,per_number=25,per_prefix=1500,otp=8,countries='{LR,US}',blocked='{}';
        delete from finance_events where ref!='initial';delete from journal where ref!='demo-opening';update journal set amount=10""")
        self.core = lab("school")
        self.owner = session_for("owner")
        self.admin = session_for("admin")

    def send(self, key="first", phone=LR, kind="notice"):
        return self.core.submit(key, phone, "Fixture message", template=kind)

    def action(self, op, client=None, status=302, **kw):
        r = post(
            client or self.owner,
            "security_" + op,
            **dict({"reason": "Review ticket 123"}, **kw),
        )
        self.assertEqual(r.status_code, status, r.data[:170])

    def proposal(self, **kw):
        values = dict(
            mode="enabled",
            revision="1",
            daily="22.50",
            countries="LR",
            blocked="+23177",
            per_number="9",
            per_prefix="100",
            otp="2",
        )
        self.action("propose", **dict(values, **kw))
        if kw.get("status") == 400:
            return None
        return str(query("select id from safety_changes order by created desc limit 1"))

    def api(self):
        with self.core.tx() as c:
            token, key = d.issue(c, "Security test", d.SCOPES, "127.0.0.1/32")

        def call(endpoint, body):
            return app.test_client().post(
                "/v1/" + endpoint,
                json=body,
                headers={
                    "Authorization": "Bearer " + token,
                    "Idempotency-Key": "testing",
                },
            )

        return call, key

    def test_freeze(self):
        self.action("freeze")
        with self.assertRaises(Denied):
            self.send()
        self.assertEqual(query("select count(*) from messages"), 0)
        self.assertEqual(query("select count(*) from exposure"), 0)

    def test_queued_hold(self):
        j = self.send()
        self.action("freeze")
        with self.core.tx() as c:
            self.assertFalse(d.run_job(c, self.core, j))
        self.assertEqual(query("select state from messages"), "held")
        self.assertEqual(query("select status from exposure"), "released")
        self.assertEqual(
            query("select count(*) from finance_events where kind='invoice'"), 0
        )

    def test_inbound_stop_during_freeze(self):
        self.action("freeze")
        with self.core.tx() as c:
            studio.incoming(c, self.core, "fixture-stop", LR, "STOP")
        self.assertTrue(
            query(
                "select bool_and(suppressed) from permissions where tenant='school' and destination='"
                + LR
                + "'"
            )
        )

    def test_atomic_api_burst(self):
        call, key = self.api()
        with self.core.tx() as c:
            ids = [
                str(
                    d.dispatch(
                        c,
                        self.core,
                        key["family"],
                        "quotes",
                        dict(NOTICE, reference=f"bulk-{i}"),
                        "",
                    )[1]["id"]
                )
                for i in range(100)
            ]
        self.assertEqual(call("messages/bulk", dict(quote_ids=ids)).status_code, 422)
        self.assertEqual(query("select count(*) from messages"), 0)
        self.assertEqual(
            query("select count(*) from journal where credit='reserved'"), 0
        )
        self.assertEqual(query("select rule from safety_cases"), "Recipient burst")

    def test_rollback_signal(self):
        query("update protection set daily=.01")
        with self.assertRaises(Denied):
            self.send()
        self.assertEqual(query("select rule from safety_cases"), "Spend limit")
        self.assertEqual(query("select count(*) from messages"), 0)

    def test_duplicate_retry(self):
        query("update protection set daily=.02")
        j = self.send()
        self.assertEqual(j, self.send())
        self.assertEqual(query("select count(*) from messages"), 1)
        self.assertEqual(query("select rule from safety_cases"), "Spend warning")

    def test_concurrent_limit(self):
        query("update protection set daily=.04")

        def attempt(i):
            try:
                self.send(str(i))
                return 1
            except Denied:
                return 0

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(attempt, range(8))), 2)
        self.assertEqual(query("select sum(amount) from exposure"), Decimal(".04"))
        self.assertEqual(
            query("select hits from safety_cases where rule='Spend limit'"), 6
        )

    def test_released_capacity(self):
        query("update protection set daily=.02")
        self.core.cancel(self.send())
        self.send("retry")

    def test_blocked_country(self):
        query("update protection set countries='{LR}'")
        with self.assertRaisesRegex(Denied, "Destination blocked"):
            self.send(phone="+12025550123")

    def test_blocked_prefix(self):
        query("update protection set blocked='{+23100}'")
        with self.assertRaisesRegex(Denied, "Destination blocked"):
            self.send()

    def test_prefix_fanout(self):
        query("update protection set per_prefix=1")
        self.send()
        with self.assertRaisesRegex(Denied, "Prefix burst"):
            self.send("two", "+231000000002")

    def test_prefix_window(self):
        query("update protection set per_prefix=1")
        self.send()
        query("update messages set created=now()-interval '61 seconds'")
        self.send("two")

    def test_otp_pumping(self):
        query("update protection set otp=1")
        self.send(kind="verification")
        with self.assertRaisesRegex(Denied, "OTP pumping"):
            self.send("two", "+231000000002", "verification")
        self.send("ordinary")

    def test_low_conversion(self):
        self.send()
        query(
            """insert into challenges(tenant,id,job,created) select tenant,gen_random_uuid(),id,now()-interval '6 minutes' from messages,generate_series(1,10)"""
        )
        with self.assertRaisesRegex(Denied, "Unverified OTP surge"):
            self.send("verification", kind="verification")
        query("update challenges set consumed=true")
        self.send("again", kind="verification")

    def test_independent_policy(self):
        ref = self.proposal()
        self.action("approve", id=ref, status=403)
        self.action("approve", self.admin, id=ref)
        self.assertEqual(
            query("select daily from protection where tenant='school'"),
            Decimal("22.50"),
        )
        self.action("approve", self.admin, id=ref, status=400)

    def test_admin_self_review(self):
        self.owner = self.admin
        self.action("approve", id=self.proposal(), status=400)

    def test_stale_restore(self):
        ref = self.proposal()
        self.action("freeze")
        self.action("approve", self.admin, id=ref, status=400)
        self.action("approve", self.admin, id=self.proposal(revision="2"))
        self.send()

    def test_expired_request(self):
        ref = self.proposal()
        query("update safety_changes set created=now()-interval '25 hours'")
        self.action("approve", self.admin, id=ref, status=400)

    def test_invalid_policy(self):
        for k, v in (
            ("countries", "XX"),
            ("blocked", "+"),
            ("otp", "0"),
            ("daily", "NaN"),
            ("per_number", "999"),
        ):
            self.proposal(status=400, **{k: v})
        self.assertEqual(query("select count(*) from safety_changes"), 0)

    def test_roles(self):
        for name in [
            "support",
            "operator",
            "finance",
            "analyst",
            "developer",
            "approver",
        ]:
            client = session_for(name)
            self.assertEqual(client.get("/security").status_code, 403)
            self.action("freeze", client, status=403)

    def test_isolation(self):
        self.action("freeze")
        with lab("overseas").tx() as c:
            self.assertFalse(first(c, "select frozen from protection")["frozen"])
            self.assertFalse(first(c, "select * from safety_log"))
            self.assertEqual(
                c.execute(
                    "update protection set frozen=true where tenant='school'"
                ).rowcount,
                0,
            )

    def test_no_log_edits(self):
        self.action("report")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with self.core.tx() as c:
                c.execute("delete from safety_log")

    def test_workflow(self):
        self.action("report")
        ref = str(query("select id from safety_cases"))
        self.action("resolved", self.admin, id=ref, status=400)
        self.action("investigating", id=ref)
        self.action("contained", id=ref)
        self.action("resolved", id=ref, status=403)
        self.action("resolved", self.admin, id=ref)
        self.action("report")
        self.assertEqual(query("select count(*) from safety_cases"), 2)

    def test_reopened(self):
        self.action("report")
        ref = str(query("select id from safety_cases"))
        self.action("investigating", id=ref)
        self.action("contained", id=ref)
        self.action("report")
        self.assertEqual(query("select status from safety_cases"), "investigating")

    def test_revoked_credential(self):
        call, key = self.api()
        q = call("quotes", NOTICE).json["id"]
        job = call("messages", dict(quote_id=q)).json["id"]
        self.action("revoke", id=str(key["id"]))
        self.assertEqual(call("quotes", NOTICE).status_code, 401)
        with self.core.tx() as c:
            d.tick(c, self.core)
        self.assertEqual(self.core.get(job)["state"], "held")

    def test_revoke_sessions(self):
        client = session_for("operator")
        self.action("sessions", login="operator")
        self.assertEqual(client.get("/overview").status_code, 302)
        self.action("sessions", login="atlantic", status=400)

    def test_session_change(self):
        client = app.test_client()
        self.assertEqual(login(client, "operator").status_code, 302)
        self.assertEqual(
            client.get(
                "/overview", headers={"User-Agent": "Changed browser"}
            ).status_code,
            302,
        )
        self.assertEqual(query("select rule from safety_cases"), "Session changed")

    def test_lock_event(self):
        client = app.test_client()
        client.get("/login")
        with client.session_transaction() as s:
            csrf = s["csrf"]
        query("update desk.members set failures=4 where login='owner'")
        client.post(
            "/login",
            data=dict(login="owner", password="incorrect", otp="000000", csrf=csrf),
        )
        self.assertEqual(query("select rule from safety_cases"), "Account locked")
        self.assertEqual(self.owner.get("/overview").status_code, 302)

    def test_source_throttle(self):
        from .security import fingerprint

        with app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
            source = fingerprint()
        query(
            "insert into desk.signals(source,kind) select '"
            + source
            + "','Denied' from generate_series(1,20)"
        )
        self.assertEqual(login(app.test_client(), "operator").status_code, 429)

    def test_no_sensitive_signal(self):
        with self.core.tx() as c:
            risk.signal(c, "API scope")
        self.assertNotIn(
            LR, query("select row_to_json(safety_log)::text from safety_log")
        )
        self.assertNotIn(LR.encode(), self.owner.get("/security").data)

    def test_author_version_change(self):
        ref = self.proposal()
        query("update desk.members set version=version+1 where login='owner'")
        self.action("approve", self.admin, id=ref, status=400)

    def test_direct_core_freeze(self):
        query("update protection set frozen=true where tenant='school'")
        with self.assertRaises(Denied):
            self.send()
        self.assertEqual(query("select count(*) from messages"), 0)

    def test_no_previous_otp_reuse(self):
        from .spec import accounts
        import pyotp, time

        client = app.test_client()
        client.get("/recover")
        with client.session_transaction() as s:
            csrf = s["csrf"]
        _, seed, recovery = accounts["operator"]
        query(
            f"update desk.members set last_step={int(time.time() // 30) + 1} where login='operator'"
        )
        r = client.post(
            "/recover",
            data=dict(
                login="operator",
                password="synthetic-replacement",
                recovery=recovery,
                csrf=csrf,
                otp=pyotp.TOTP(seed).now(),
            ),
        )
        self.assertEqual(r.status_code, 400)

    def test_user_agent_binding_cannot_be_omitted(self):
        with self.assertRaises(psycopg.errors.NotNullViolation):
            query(
                "insert into desk.sessions(token,login,version) values('unbound','owner',1)"
            )

    def test_new_source_review(self):
        query(
            "insert into desk.signals(tenant,login,source,kind) values('school','operator','previous','Signed in')"
        )
        self.assertEqual(login(app.test_client(), "operator").status_code, 302)
        self.assertEqual(query("select rule from safety_cases"), "New sign-in source")

    def test_reject_policy(self):
        ref = self.proposal()
        self.action("reject", self.admin, id=ref)
        self.action("approve", self.admin, id=ref, status=400)
        self.assertEqual(
            query("select revision from protection where tenant='school'"), 1
        )

    def test_destination_change_after_queue(self):
        job = self.send()
        query("update protection set blocked='{+231}'")
        with self.core.tx() as c:
            self.assertFalse(d.run_job(c, self.core, job))
        self.assertEqual(query("select state from messages"), "held")
        self.assertEqual(query("select rule from safety_cases"), "Destination blocked")

    def test_risk_score_capped(self):
        with self.core.tx() as c:
            for rule in [
                "Recipient burst",
                "Unverified OTP surge",
                "API network",
                "Spend limit",
            ]:
                risk.signal(c, rule)
        self.assertIn(b"100 / 100", self.owner.get("/security").data)

    def test_tenant_cannot_resolve_other_case(self):
        self.action("report")
        ref = str(query("select id from safety_cases"))
        self.action("investigating", session_for("atlantic"), id=ref, status=400)
        self.assertEqual(query("select status from safety_cases"), "open")
