import io, json, time, unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import openpyxl
from . import studio, broadcast as b, audience
from .spec import session_for, post, query, LR
from .app import app
from .store import identity, now, lab
from core.engine import Denied


class Campaign(unittest.TestCase):
    def setUp(self):
        query("""truncate messages,receipts,backoff,content_versions,series,optouts,inbox_sms,imports cascade;
    delete from finance_events where ref!='initial';delete from journal where ref!='demo-opening';update journal set amount=10;
    update desk.members set active=true,version=1;
    update permissions set suppressed=false;update tenants set enabled=true;
    delete from contacts where phone not in ('+231000000001','+231000000002','+231000000003','+12025550123');
    update contacts set category='Staff',profile='{}',label='Alex';
    update contacts set category='Group1',profile='{"county":"Bong","tag":"gold","company":"Jampa"}' where phone='+231000000001'""")
        self.user = session_for("owner")
        self.a = session_for("approver")
        self.core = lab("school")

    def do(self, op, who=None, status=302, **data):
        r = post(who or self.user, "studio_" + op, **data)
        self.assertEqual(r.status_code, status, r.data[-340:])
        return r

    def template(self, body="Hello {name}", keyword="", title="Greeting"):
        self.do("template", title=title, body=body, keyword=keyword)
        ref = str(
            query("select id from content_versions order by created desc limit 1")
        )
        self.do("accept", self.a, id=ref)
        return ref

    def make(self, version=None, **opts):
        values = dict(
            title="Staff",
            version=version or self.template(),
            repeat="once",
            zone="Africa/Monrovia",
            start=0,
            stop=24,
            daily=3,
            budget="1",
            category="Group1",
        )
        return self.do("create", **dict(values, **opts)).location.split("=")[1]

    def approve(self, **kw):
        ref = self.make(**kw)
        self.do("submit", id=ref)
        self.do("approve", self.a, id=ref)
        return ref

    def tick(self, n=40):
        with identity() as a, self.core.tx() as c:
            b.tick(c, a, self.core, n)

    def count(self):
        return query("select count(*) from targets where job is not null")

    def state(self):
        return query("select state from waves order by created desc limit 1")

    def receive(self, text="STOP", event="x", phone=LR):
        self.do("incoming", phone=phone, text=text, event=event)
        return str(query("select id from inbox_sms order by received desc limit 1"))

    def callback(self, **kw):
        d = dict(
            number="9001",
            account="school-local",
            phone=LR,
            event="carrier-1",
            text="sToP",
        )
        stamp = kw.pop("stamp", str(int(time.time())))
        raw = json.dumps(dict(d, **kw)).encode()
        return app.test_client().post(
            "/lab/inbound/school",
            data=raw,
            headers={
                "X-Jampa-Timestamp": stamp,
                "X-Jampa-Signature": studio.signature("school", stamp, raw),
            },
        )

    def test_end_to_end(self):
        ref = self.approve(
            version=self.template("Hello {name} of {company} in {county}")
        )
        self.assertIn(b"Alex of Jampa", self.user.get("/studio?run=" + ref).data)
        self.tick()
        self.tick()
        self.assertEqual(self.count(), 1)
        with self.core.tx() as c:
            x = studio.report(c)[0]
            self.assertEqual((x["sent"], x["delivered"], x["parts"]), (1, 1, 1))
            self.assertEqual(str(x["margin"]), "0.00900000")
        self.assertEqual(self.state(), "completed")

    def test_concurrent(self):
        self.approve()
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _: self.tick(), range(4)))
        self.assertEqual(
            query("select count(*) from finance_events where kind='invoice'"), 1
        )

    def test_template_review(self):
        self.do("template", title="First", body="Hi")
        key = str(query("select id from content_versions"))
        self.do("accept", id=key, status=400)
        self.do("decline", self.a, id=key, status=400)
        self.do("decline", self.a, id=key, note="Change copy")
        self.assertEqual(query("select state from content_versions"), "rejected")

    def test_self_approval(self):
        ref = self.make()
        self.do("submit", id=ref)
        self.do("approve", id=ref, status=400)
        self.do("reject", self.a, id=ref, note="Wrong date")
        self.assertEqual(self.state(), "rejected")

    def test_template_superseded(self):
        self.approve()
        self.template(body="Changed")
        self.tick()
        self.assertEqual(self.state(), "paused")
        self.assertEqual(query("select max(revision) from content_versions"), 2)

    def test_changed_contact(self):
        self.approve()
        query("update contacts set label='Changed'")
        self.tick()
        self.assertEqual(self.state(), "paused")
        self.assertEqual(self.count(), 0)

    def test_exclusions(self):
        self.approve(category="")
        self.receive("  sToP   ")
        self.tick()
        self.assertEqual(self.count(), 3)
        self.assertEqual(
            query("select count(*) from targets where state='excluded'"), 1
        )

    def test_no_additions(self):
        self.approve()
        query("update contacts set category='Group1'")
        self.tick()
        self.assertEqual(self.count(), 1)

    def test_filters(self):
        self.approve(category="", tag="GOLD", county="bong")
        self.tick()
        self.assertEqual(self.count(), 1)

    def test_variables(self):
        for body in [
            "Hi {password}",
            "Hello {name.company}",
            "Click www.example.org",
            "http://example.org",
            "{name!r}",
        ]:
            self.do("template", body=body, title="Blocked", status=400)
        ref = self.make(version=self.template("Hello {company}"), category="Staff")
        self.do("submit", id=ref, status=400)

    def test_budget(self):
        key = self.make(budget="0.01")
        self.do("submit", id=key, status=400)

    def test_insufficient(self):
        self.approve()
        query("update journal set amount=0.01")
        self.tick()
        self.assertEqual(self.state(), "paused")
        self.assertEqual(query("select count(*) from messages"), 0)

    def test_approval_revocation(self):
        self.approve()
        query("update desk.members set active=false where login='approver'")
        self.tick()
        self.assertEqual(self.count(), 0)

    def test_pause_resume(self):
        ref = self.approve(category="")
        self.tick(1)
        self.do("pause", id=ref)
        self.tick()
        self.assertEqual(self.count(), 1)
        self.do("resume", id=ref, status=400)
        self.do("resume", self.a, id=ref)
        self.tick()
        self.assertEqual(self.count(), 4)

    def test_cancel_partial(self):
        ref = self.approve(category="")
        self.tick(2)
        self.do("cancel", id=ref)
        self.tick()
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.state(), "cancelled")

    def test_expiry(self):
        self.approve()
        query("update waves set expires=now()-interval '1 minute'")
        self.tick()
        self.assertEqual(self.state(), "expired")

    def test_quiet(self):
        at = now()
        with patch.object(b, "now", return_value=at):
            self.approve(start=(at.hour + 1) % 24, stop=(at.hour + 1) % 24 + 1)
            self.tick()
        self.assertEqual(self.count(), 0)
        with patch.object(b, "now", return_value=at + timedelta(hours=1)):
            self.tick()
        self.assertEqual(self.count(), 1)

    def test_dst(self):
        tz = audience.zone("America/New_York")
        for local in ["2026-03-08T02:30", "2026-11-01T01:30"]:
            with self.assertRaises(Denied):
                b.localize(datetime.fromisoformat(local), tz)
        with self.assertRaises(Denied):
            audience.zone("unknown/place")

    def test_repeat_limits(self):
        end = str(now().date() + timedelta(days=30))
        self.assertEqual(len(b.schedule("", "weekly", "10", end, "Africa/Monrovia")), 5)
        for count in ("0", "367", "-1"):
            with self.assertRaises(Denied):
                b.schedule("", "daily", count, end, "Africa/Monrovia")

    def test_daily_limit(self):
        self.approve(daily=1)
        self.tick()
        self.approve(daily=1)
        self.tick()
        self.assertEqual(self.count(), 1)

    def test_new_approval(self):
        self.approve(
            repeat="weekly", count="2", end=str(now().date() + timedelta(days=14))
        )
        self.tick()
        self.assertEqual(self.state(), "draft")
        self.assertEqual(self.count(), 1)

    def test_annual(self):
        for name in b.AUTO:
            current = now()
            yesterday = (current - timedelta(days=1)).date()
            query(
                "update contacts set profile=jsonb_build_object('"
                + name
                + "','2000-"
                + current.strftime("%m-%d")
                + "')"
            )
            with patch.object(b, "now", return_value=current - timedelta(days=1)):
                self.approve(
                    repeat=name, count="2", end=str(yesterday + timedelta(days=1))
                )
                self.tick()
            self.tick()
            self.tick()
            self.assertEqual(self.state(), "completed")
        self.assertEqual(self.count(), 2)

    def test_analytics(self):
        self.approve()
        self.tick()
        for actor in ["admin", "owner", "finance", "analyst"]:
            u = session_for(actor)
            r = u.get("/studio?export=csv")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(b"margin" in r.data, actor != "analyst")
            self.assertNotIn(LR.encode(), r.data)
            self.assertEqual(u.get("/studio?live=1").json["runs"][0]["delivered"], "1")
        self.assertFalse(session_for("atlantic").get("/studio?live=1").json["runs"])

    def test_roles(self):
        for actor in ("developer", "analyst", "finance", "approver", "support"):
            self.do("incoming", session_for(actor), status=403)
        self.assertEqual(session_for("developer").get("/studio").status_code, 403)

    def test_signature_replay(self):
        self.assertEqual(
            app.test_client().post("/lab/inbound/school", data="{}").status_code, 401
        )
        self.assertEqual(
            self.callback(stamp=str(int(time.time()) - 301)).status_code, 401
        )
        self.assertEqual(self.callback(number="9002").status_code, 400)
        self.assertEqual(self.callback().json["id"], self.callback().json["id"])
        self.assertEqual(self.callback(text="START").status_code, 400)
        self.assertEqual(query("select count(*) from inbox_sms"), 1)

    def test_start(self):
        self.receive()
        key = self.receive("START", "y")
        self.assertTrue(
            query(
                "select bool_and(suppressed) from permissions where tenant='school' and destination='"
                + LR
                + "'"
            )
        )
        self.do(
            "renew", session_for("operator"), id=key, evidence="test-123", status=403
        )
        self.do("renew", id=key, evidence="x", status=400)
        self.do("renew", id=key, evidence="test-123")
        self.assertTrue(
            query(
                "select suppressed from permissions where tenant='school' and destination='"
                + LR
                + "' and template='verification'"
            )
        )
        self.assertFalse(
            query(
                "select suppressed from permissions where tenant='school' and destination='"
                + LR
                + "' and template='notice'"
            )
        )

    def test_stale_start(self):
        self.receive()
        key = self.receive("START", "y")
        self.receive("STOP", "z")
        self.do("renew", id=key, evidence="test-123", status=400)

    def test_unknown(self):
        self.receive("NoSuchWord")
        self.assertEqual(query("select status from inbox_sms"), "quarantined")
        self.assertEqual(query("select count(*) from messages"), 0)

    def test_help(self):
        self.template("Call the test help desk", "HELP")
        self.receive(" help ")
        self.receive("HELP", "y")
        self.assertEqual(query("select count(*) from messages"), 1)
        self.assertEqual(
            query("select count(*) from finance_events where kind='invoice'"), 1
        )

    def test_keyword_guard(self):
        self.do(
            "template", title="Unsafe", keyword="STOP", body="Hello there", status=400
        )
        self.template("Here is information", "INFO")
        self.receive()
        self.receive("INFO", "y")
        self.assertEqual(query("select count(*) from messages"), 0)

    def test_manual_reply(self):
        key = self.receive("HELP")
        self.assertEqual(
            post(
                session_for("support"),
                "studio_thread",
                id=key,
                notes="Private note",
                status="assigned",
            ).status_code,
            302,
        )
        self.approve(thread=key, category="")
        self.tick()
        self.assertTrue(query("select replied is not null from inbox_sms"))
        self.assertEqual(query("select agent from inbox_sms"), "support")
        self.assertNotIn(b"Private note", self.user.get("/studio").data)

    def upload(self, rows):
        wb = openpyxl.Workbook()
        for row in rows:
            wb.active.append(row)
        data = io.BytesIO()
        wb.save(data)
        return data.getvalue()

    def test_excel(self):
        raw = self.upload(
            [
                ["mobile", "person", "county", "birthday"],
                ["+12025550150", "Joe", "Bong", datetime(2000, 7, 8)],
            ]
        )
        with self.core.tx() as c:
            key = audience.preview(c, raw, "a.xlsx", "mobile", "person", "owner")
            self.assertEqual(audience.commit(c, str(key), "owner", "A", "sample"), 1)
        self.assertEqual(
            query("select profile->>'birthday' from contacts where label='Joe'"),
            "2000-07-08",
        )

    def test_no_formulas(self):
        raw = self.upload([["phone", "name"], ["+12025550150", "=1+2"]])
        with self.assertRaises(Denied), self.core.tx() as c:
            audience.preview(c, raw, "a.xlsx", "phone", "name", "owner")

    def test_duplicate_conflict(self):
        with self.core.tx() as c:
            key = audience.preview(
                c,
                b"phone,name\n+12025550150,A\n+12025550150,B",
                "a.csv",
                "phone",
                "name",
                "owner",
            )
            self.assertEqual(audience.commit(c, str(key), "owner", "A", "sample"), 0)

    def test_stop_during_import(self):
        with self.core.tx() as c:
            key = audience.preview(
                c, b"phone,name\n+12025550150,A", "a.csv", "phone", "name", "owner"
            )
        self.receive(phone="+12025550150")
        with self.core.tx() as c:
            self.assertEqual(audience.commit(c, str(key), "owner", "A", "sample"), 0)

    def test_size(self):
        for raw in (b"a" * 5242881, b"phone,name\n" + b"bad,m\n" * 10001):
            with self.assertRaises(Denied), self.core.tx() as c:
                audience.preview(c, raw, "x.csv", "phone", "name", "owner")

    def test_freeze_pauses_approved_run(self):
        self.approve()
        self.assertEqual(
            post(self.user, "security_freeze", reason="Synthetic risk").status_code, 302
        )
        try:
            self.tick()
            self.assertEqual(self.state(), "paused")
            self.assertEqual(self.count(), 0)
            self.assertEqual(
                query("select count(*) from finance_events where kind='invoice'"), 0
            )
        finally:
            query("update protection set frozen=false")

    def test_freeze_holds_automatic_reply(self):
        self.template("Call the test help desk", "HELP")
        self.assertEqual(
            post(self.user, "security_freeze", reason="Synthetic incident").status_code,
            302,
        )
        try:
            self.receive("HELP")
            self.assertIn("Security hold", query("select notes from inbox_sms"))
            self.assertEqual(query("select count(*) from messages"), 0)
        finally:
            query("update protection set frozen=false")
