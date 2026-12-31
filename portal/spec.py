import concurrent.futures
import io
import json
import re
import secrets
import statistics
import time
import unittest

import pyotp

from core.fixture import admin

from .app import app, pages, schedule
from .store import ROOT, digest, first, identity, lab, preview

accounts = json.loads((ROOT / "accounts.json").read_text())
app.testing = True
LR = "+231000000001"


def session_for(user):
    from .security import fingerprint
    from importlib.metadata import version

    with app.test_request_context(
        "/",
        environ_base={
            "REMOTE_ADDR": "127.0.0.1",
            "HTTP_USER_AGENT": "Werkzeug/" + version("werkzeug"),
        },
    ):
        binding = fingerprint(True)
    token = secrets.token_urlsafe()
    with identity() as c:
        ver = first(c, "select version from members where login=%s", user)["version"]
        c.execute(
            "insert into sessions(token,login,version,binding) values(%s,%s,%s,%s)",
            (digest(token), user, ver, binding),
        )
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(sid=token, version=ver, csrf="test")
    return client


def post(client, op, **data):
    response = client.post("/action/" + op, data=dict(csrf="test", **data))
    if "file" in data:
        response.request.environ["wsgi.input"].close()
    return response


def login(client, user):
    client.get("/login")
    pw, seed, _ = accounts[user]
    with client.session_transaction() as s:
        csrf = s["csrf"]
    return client.post(
        "/login",
        data=dict(csrf=csrf, login=user, password=pw, otp=pyotp.TOTP(seed).now()),
    )


def query(sql):
    with admin() as db:
        cur = db.execute(sql)
        if cur.description:
            return cur.fetchone()[0]


class Portal(unittest.TestCase):
    def setUp(self):
        query(
            "truncate optouts,inbox_sms,drafts,cases,imports,desk.changes; update desk.members set active=true,failures=0,last_step=-1,locked_until=null; update tenants set enabled=true; update permissions set suppressed=false;update routes set healthy=true"
        )
        self.client = session_for("owner")

    def campaign(self):
        r = post(
            self.client, "draft", title="Notice", body="Hello {name}", phone=[LR, LR]
        )
        self.assertEqual(r.status_code, 302)
        job = str(query("select id from drafts"))
        self.assertEqual(post(self.client, "submit", id=job).status_code, 302)
        return job

    def test_auth(self):
        remaining = 30 - time.time() % 30
        if remaining < 3:
            time.sleep(remaining + 0.05)
        c = app.test_client()
        self.assertEqual(c.get("/overview").status_code, 302)
        self.assertEqual(login(c, "owner").status_code, 302)
        self.assertEqual(c.get("/overview").status_code, 200)
        self.assertNotEqual(login(app.test_client(), "owner").status_code, 302)

    def test_csrf(self):
        self.assertEqual(
            self.client.post("/action/delete", data={"phone": LR}).status_code, 403
        )

    def test_headers(self):
        page = self.client.get("/overview")
        self.assertIn("frame-ancestors 'none'", page.headers["Content-Security-Policy"])
        self.assertEqual(page.headers["Cache-Control"], "no-store")

    def test_idle(self):
        adm = session_for("admin")
        query("update desk.sessions set touched=now()-interval '16 minutes'")
        self.assertEqual(adm.get("/overview").status_code, 302)
        self.assertEqual(self.client.get("/overview").status_code, 200)
        query("update desk.sessions set touched=now()-interval '31 minutes'")
        self.assertEqual(self.client.get("/overview").status_code, 302)

    def test_roles(self):
        for user in (
            "owner",
            "operator",
            "analyst",
            "finance",
            "developer",
            "approver",
            "admin",
            "support",
        ):
            c = session_for(user)
            for page in set(" ".join(pages.values()).split()):
                self.assertEqual(
                    c.get("/" + page).status_code,
                    200 if page in pages[user].split() else 403,
                    (user, page),
                )

    def test_revocation(self):
        user = session_for("analyst")
        self.assertEqual(user.get("/reports?export=pdf").status_code, 200)
        post(self.client, "disable", user="analyst")
        self.assertEqual(user.get("/reports?export=pdf").status_code, 302)

    def test_privilege(self):
        for user, op in [
            ("operator", "invite"),
            ("approver", "stop"),
            ("support", "resume"),
            ("analyst", "draft"),
            ("finance", "contact"),
            ("owner", "switch"),
        ]:
            self.assertEqual(post(session_for(user), op).status_code, 403)

    def test_session_revoke(self):
        other = session_for("owner")
        post(self.client, "revoke_all")
        self.assertEqual(other.get("/overview").status_code, 302)

    def test_invitation(self):
        r = post(self.client, "invite", user="unitcase", role="analyst")
        token = re.search(rb'id="invite">([^<]+)', r.data).group(1).decode()
        c = app.test_client()
        c.get("/join")
        with c.session_transaction() as s:
            csrf = s["csrf"]
        data = dict(invite=token, password=secrets.token_urlsafe(), csrf=csrf)
        self.assertEqual(c.post("/join", data=data).status_code, 200)
        self.assertEqual(c.post("/join", data=data).status_code, 400)

    def test_recovery(self):
        c = app.test_client()
        c.get("/recover")
        old = session_for("atlantic")
        with c.session_transaction() as s:
            csrf = s["csrf"]
        _, seed, code = accounts["atlantic"]
        data = dict(
            login="atlantic",
            password=secrets.token_urlsafe(),
            recovery=code,
            otp=pyotp.TOTP(seed).now(),
            csrf=csrf,
        )
        self.assertEqual(c.post("/recover", data=data).status_code, 200)
        c.get("/recover")
        with c.session_transaction() as s:
            data["csrf"] = s["csrf"]
        self.assertEqual(c.post("/recover", data=data).status_code, 400)
        self.assertEqual(old.get("/overview").status_code, 302)

    def test_approval(self):
        j = self.campaign()
        self.assertEqual(post(self.client, "approve", id=j).status_code, 400)
        self.assertEqual(post(self.client, "simulate", id=j).status_code, 400)
        a = session_for("approver")
        post(a, "approve", id=j)
        post(a, "pause", id=j)
        self.assertEqual(post(self.client, "simulate", id=j).status_code, 400)
        post(a, "resume_batch", id=j)
        self.assertEqual(post(self.client, "simulate", id=j).status_code, 302)
        self.assertEqual(post(self.client, "simulate", id=j).status_code, 400)
        self.assertEqual(query("select count(*) from messages where family='batch'"), 1)

    def test_cancel(self):
        j = self.campaign()
        post(self.client, "cancel", id=j)
        self.assertEqual(
            post(session_for("approver"), "approve", id=j).status_code, 400
        )

    def test_approver_removed(self):
        j = self.campaign()
        post(session_for("approver"), "approve", id=j)
        post(self.client, "disable", user="approver")
        self.assertEqual(post(self.client, "simulate", id=j).status_code, 400)

    def test_permission(self):
        j = self.campaign()
        post(session_for("approver"), "approve", id=j)
        post(self.client, "suppress", phone=LR)
        self.assertEqual(post(self.client, "simulate", id=j).status_code, 400)
        self.assertEqual(
            query(
                "select count(*) from messages where request_key like '"
                + j.replace("-", "")
                + "%'"
            ),
            0,
        )

    def test_scheduled(self):
        j = self.campaign()
        post(session_for("approver"), "approve", id=j)
        query(
            "update drafts set snapshot=jsonb_set(snapshot,'{scheduled}','true'),created=now()-interval '1 hour',due=now()-interval '1 minute'"
        )
        schedule()
        schedule()
        self.assertEqual(query("select status from drafts"), "completed")

    def test_controls(self):
        a = session_for("admin")
        self.assertEqual(
            post(a, "stop", kind="route", target="local", reason="test").status_code,
            302,
        )
        j = str(query("select id from desk.changes"))
        self.assertEqual(post(a, "resume", id=j, decision="resume").status_code, 400)
        self.assertEqual(
            post(
                session_for("reviewer"), "resume", id=j, decision="resume"
            ).status_code,
            302,
        )

    def test_xss(self):
        post(
            self.client,
            "ticket",
            kind="Incident",
            subject="<script>alert(1)</script>",
            priority="Urgent",
            notes="X",
        )
        self.assertNotIn(b"<script>alert", self.client.get("/support").data)
        self.assertNotIn(b"alert(1)", session_for("atlantic").get("/support").data)

    def test_csv(self):
        raw = b"phone,name\n+12025550165,Abby\n+12025550165,Again\nno,bad\n"
        r = post(
            self.client,
            "upload",
            file=(io.BytesIO(raw), "x.csv"),
            name_col="name",
            phone_col="phone",
        )
        self.assertEqual(r.status_code, 302)
        self.assertIn(b"Duplicate", self.client.get(r.location).data)
        key = r.location.split("=")[-1]
        self.assertEqual(
            post(
                self.client, "import", id=key, category="Sample", evidence="lab"
            ).status_code,
            302,
        )
        self.assertEqual(
            post(
                self.client, "import", id=key, category="Sample", evidence="lab"
            ).status_code,
            400,
        )
        self.assertEqual(
            query("select count(*) from permissions where destination='+12025550165'"),
            0,
        )

    def test_bad_upload(self):
        for raw in [b"\xff", b'phone,name\n"unfinished', b"", b"a" * 5242881]:
            self.assertEqual(
                post(
                    self.client,
                    "upload",
                    file=(io.BytesIO(raw), "x.csv"),
                    name_col="name",
                    phone_col="phone",
                ).status_code,
                400,
            )

    def test_exports(self):
        pdf = self.client.get("/reports?export=pdf")
        csv = self.client.get("/reports?export=csv")
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        self.assertNotIn(LR.encode(), csv.data)
        self.assertIn(b"Destination", csv.data)
        self.assertEqual(
            session_for("atlantic").get("/reports?export=csv").data.count(b"\n"), 1
        )

    def test_performance(self):
        clients = [session_for("owner") for _ in range(10)]

        def bench(client):
            result = []
            for path in ["/overview", "/messages", "/overview"]:
                t = time.monotonic()
                self.assertEqual(client.get(path).status_code, 200)
                result.append(time.monotonic() - t)
            return result

        with concurrent.futures.ThreadPoolExecutor(10) as pool:
            times = sum(pool.map(bench, clients), [])
        p95 = statistics.quantiles(times, n=100, method="inclusive")[94]
        print("10 concurrent sessions, 30 reads, p95 seconds", round(p95, 3))
        self.assertLess(p95, 2)

    def test_preview_volume(self):
        core = lab("school")
        with admin() as db:
            db.execute(
                """insert into contacts(tenant,phone,label,category,evidence) select 'school','+23100'||n,'Name','Bulk','lab' from generate_series(1000000,1000999) n"""
            )
            db.execute(
                """insert into permissions select 'school',phone,'LR','fixture','JAMPA','service','notice',now()+interval '1 day',false,'99900071' from contacts where category='Bulk'"""
            )
        with core.tx() as c:
            phones = [
                r["phone"]
                for r in c.execute("select phone from contacts where category='Bulk'")
            ]
            start = time.monotonic()
            rows = preview(core, c, "Hello {name}", phones)
            elapsed = time.monotonic() - start
            print("1000 eligible preview seconds", round(elapsed, 3))
            self.assertEqual(sum("cost" in r for r in rows), 1000)
            self.assertLess(elapsed, 15)

    def test_platform_stop(self):
        a = session_for("admin")
        self.assertEqual(
            post(
                a, "stop", kind="platform", target="all", reason="exercise"
            ).status_code,
            302,
        )
        self.assertEqual(query("select count(*) from tenants where enabled"), 0)
        self.assertEqual(
            query("select count(*) from desk.changes where decision='pending'"), 2
        )

    def test_copy(self):
        j = self.campaign()
        self.assertIn(b"Hello {name}", self.client.get("/campaigns?copy=" + j).data)
        self.assertEqual(
            session_for("atlantic").get("/campaigns?copy=" + j).status_code, 404
        )

    def test_expired_invite(self):
        r = post(self.client, "invite", user="expireduser", role="analyst")
        token = re.search(rb'id="invite">([^<]+)', r.data).group(1).decode()
        query("update desk.members set deadline=now() where login='expireduser'")
        self.assertEqual(
            self.client.post(
                "/join",
                data=dict(invite=token, password=secrets.token_urlsafe(), csrf="test"),
            ).status_code,
            400,
        )

    def test_csv_stale(self):
        raw = b"phone,name\n+12025550162,Ann\n"
        r = post(
            self.client,
            "upload",
            file=(io.BytesIO(raw), "x.csv"),
            name_col="name",
            phone_col="phone",
        )
        key = r.location.split("=")[-1]
        query("update imports set expires=now()")
        self.assertEqual(
            post(
                self.client, "import", id=key, category="Sample", evidence="lab"
            ).status_code,
            400,
        )

    def test_test_grant(self):
        phone = "+12025550150"
        a = session_for("admin")
        self.assertEqual(
            post(
                self.client,
                "contact",
                phone=phone,
                label="Grant example",
                category="Staff",
                evidence="Test",
            ).status_code,
            302,
        )
        self.assertEqual(
            post(self.client, "request_grant", phone=phone).status_code, 302
        )
        key = str(query("select id from desk.changes"))
        self.assertEqual(post(a, "grant", id=key, decision="approve").status_code, 302)
        self.assertEqual(post(self.client, "suppress", phone=phone).status_code, 302)
        self.assertEqual(
            post(self.client, "request_grant", phone=phone).status_code, 400
        )

    def test_stale_export(self):
        u = session_for("finance")
        self.assertEqual(u.get("/reports?export=csv").status_code, 200)
        post(self.client, "role", user="finance", role="developer")
        self.assertEqual(u.get("/reports?export=csv").status_code, 302)
        post(self.client, "role", user="finance", role="finance")

    def test_cross_workspace(self):
        adm = session_for("admin")
        self.assertEqual(post(adm, "switch", org="overseas").status_code, 302)
        self.assertEqual(
            post(
                adm, "stop", kind="tenant", target="school", reason="old tab"
            ).status_code,
            403,
        )
