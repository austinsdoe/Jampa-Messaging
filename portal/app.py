"""Loopback-only Jampa customer and operations portals."""

import csv
import hmac
import io
import re
import secrets
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pyotp
from flask import (
    Flask,
    abort,
    flash,
    g,
    make_response,
    redirect,
    render_template,
    request,
    session,
)
from psycopg.types.json import Jsonb
from werkzeug.security import check_password_hash, generate_password_hash

from core.engine import Denied, first, lab, need

from . import money, finance, developer, audience, studio, security
from .store import (
    ORGS,
    ROLES,
    ROOT,
    digest,
    dispatch,
    identity,
    log,
    normalize,
    now,
    preview,
    vault,
)

app = Flask(__name__)
app.register_blueprint(developer.bp)
app.register_blueprint(studio.bp)
app.config.update(
    SECRET_KEY=(ROOT / "session.key").read_bytes(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    MAX_CONTENT_LENGTH=5 * 1024 * 1024 + 65536,
    TRUSTED_HOSTS=["localhost", "127.0.0.1"],
)
pages = {
    "owner": "overview contacts studio inbox campaigns approvals messages senders reports billing integrations team support security audit",
    "operator": "overview contacts studio inbox campaigns messages senders support",
    "approver": "overview studio approvals messages reports support",
    "analyst": "overview studio messages reports support",
    "finance": "overview studio reports billing support",
    "developer": "overview integrations support",
    "admin": "overview organizations routes controls studio inbox messages reports billing support security audit",
    "support": "overview inbox messages support",
}
titles = {
    "security": "Security center",
    "studio": "Campaign studio",
    "inbox": "SMS inbox",
    "overview": "Overview",
    "messages": "Message log",
    "approvals": "Approvals",
    "organizations": "Organizations",
    "controls": "Review queue",
    "support": "Support",
    "billing": "Billing & wallets",
    "audit": "Audit log",
    "team": "Team access",
    "senders": "Sender IDs",
}


def val(name, limit=120, optional=False):
    x = request.form.get(name, "").strip()
    need(
        (x or optional) and len(x) <= limit and "\x00" not in x,
        "Check the required fields and length limits.",
    )
    return x


def mask(number):
    return "••• ••• " + number[-4:]


def sid():
    return digest(session.get("sid", ""))


def token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe()
    return session["csrf"]


app.jinja_env.globals.update(
    csrf=token, mask=mask, titles=titles, orgs=ORGS, roles=ROLES
)


@app.after_request
def headers(r):
    r.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        }
    )
    return r


@app.before_request
def guard():
    if request.blueprint in ("developer", "inbound"):
        return
    if request.method == "POST" and (
        not session.get("csrf")
        or not hmac.compare_digest(
            session["csrf"].encode(), request.form.get("csrf", "").encode()
        )
    ):
        abort(403)
    if request.endpoint in ("static", "login", "join", "recover", "ready"):
        return
    with identity() as c:
        u = first(
            c,
            """update sessions s set touched=now() from members m where s.token=%s and m.login=s.login and m.active and s.version=m.version
          and s.created>now()-interval '12 hours' and s.touched>now()-case when m.tenant='platform' then interval '15 minutes' else interval '30 minutes' end
          returning m.login,m.role,m.tenant,m.version,s.binding""",
            sid(),
        )
        if u and not hmac.compare_digest(u["binding"], security.fingerprint(True)):
            c.execute("delete from sessions where token=%s", (sid(),))
            security.notice(c, u, "Session changed")
            u = None
    if not u:
        session.clear()
        return redirect("/login")
    g.user = u["login"]
    g.role = u["role"]
    g.staff = u["tenant"] == "platform"
    g.org = session.get("workspace", "school") if g.staff else u["tenant"]
    g.nav = pages[g.role].split()
    g.core = lab(g.org)


def require(*roles):
    if g.role not in roles:
        abort(403)


@app.errorhandler(Denied)
def bad(exc):
    return render_template("error.html", message=str(exc).replace("_", " ")), 400


@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
def error(exc):
    return render_template("error.html", message=exc.description), exc.code


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = val("login").lower()
        with identity() as c:
            if security.throttle(c):
                flash("Please wait before signing in again.")
                return render_template("login.html", mode="login"), 429
            u = first(c, "select * from members where login=%s for update", user)
            step = int(time.time() // 30)
            ok = (
                u
                and u["active"]
                and u["password"]
                and (not u["locked_until"] or u["locked_until"] < now())
                and check_password_hash(u["password"], val("password", 256))
            )
            if (
                ok
                and u["last_step"] < step
                and pyotp.TOTP(vault().decrypt(u["seed"].encode()).decode()).verify(
                    val("otp", 10)
                )
            ):
                c.execute(
                    "update members set failures=0,last_step=%s,locked_until=null where login=%s",
                    (step, user),
                )
                session.clear()
                session["version"] = u["version"]
                session["sid"] = secrets.token_urlsafe(32)
                c.execute(
                    "insert into sessions(token,login,version,binding) values(%s,%s,%s,%s)",
                    (sid(), user, u["version"], security.fingerprint(True)),
                )
                last = first(
                    c,
                    "select source from signals where login=%s and kind='Signed in' order by stamp desc limit 1",
                    user,
                )
                if last and last["source"] != security.fingerprint():
                    security.notice(c, u, "New sign-in source")
                security.notice(c, u, "Signed in")
                log(c, u["tenant"], user, "Signed in")
                return redirect("/overview")
            security.notice(c, u, "Denied")
            if u and (not u["locked_until"] or u["locked_until"] < now()):
                if u["failures"] >= 4:
                    security.notice(c, u, "Account locked")
                    c.execute("delete from sessions where login=%s", (user,))
                    c.execute(
                        "update members set version=version+1 where login=%s", (user,)
                    )
                c.execute(
                    """update members set failures=failures+1,locked_until=case when failures>=4 then now()+interval '5 minutes' else locked_until end where login=%s""",
                    (user,),
                )
                log(c, u["tenant"], user, "Sign-in denied")
            flash(
                "Check your credentials and use a fresh authenticator code. After five failures, wait five minutes."
            )
    return render_template("login.html", mode="login")


@app.route("/join", methods=["GET", "POST"])
def join():
    if request.method == "POST":
        password = val("password", 256)
        need(len(password) >= 12, "Use at least 12 characters.")
        seed = pyotp.random_base32()
        recovery = secrets.token_urlsafe(20)
        with identity() as c:
            row = first(
                c,
                """update members set password=%s,seed=%s,recovery=%s,invite=null where invite=%s and active and deadline>now() and password is null returning login,tenant""",
                generate_password_hash(password),
                vault().encrypt(seed.encode()).decode(),
                digest(recovery),
                digest(val("invite")),
            )
            need(row, "Invitation invalid or expired.")
            log(c, row["tenant"], row["login"], "Activated account")
        return render_template(
            "login.html",
            mode="enrolled",
            seed=seed,
            recovery=recovery,
            user=row["login"],
        )
    return render_template("login.html", mode="join")


@app.route("/recover", methods=["GET", "POST"])
def recover():
    if request.method == "POST":
        user = val("login")
        pw = val("password", 256)
        need(len(pw) >= 12, "Use at least 12 characters.")
        with identity() as c:
            if security.throttle(c):
                return render_template(
                    "error.html", message="Please wait before trying again."
                ), 429
            u = first(
                c,
                "select * from members where login=%s and active and recovery=%s for update",
                user,
                digest(val("recovery")),
            )
            if not (
                u
                and u["last_step"] < int(time.time() // 30)
                and pyotp.TOTP(vault().decrypt(u["seed"].encode()).decode()).verify(
                    val("otp", 10)
                )
            ):
                security.notice(c, u, "Denied")
                return render_template(
                    "error.html", message="Recovery evidence invalid."
                ), 400
            new = secrets.token_urlsafe(20)
            c.execute(
                "update members set password=%s,version=version+1,recovery=%s,failures=0,locked_until=null,last_step=%s where login=%s",
                (generate_password_hash(pw), digest(new), int(time.time() // 30), user),
            )
            c.execute("delete from sessions where login=%s", (user,))
            security.notice(c, u, "Account recovery")
            log(c, u["tenant"], user, "Recovered account")
            session.clear()
        return render_template("login.html", mode="enrolled", user=user, recovery=new)
    return render_template("login.html", mode="recover")


@app.post("/logout")
def logout():
    with identity() as c:
        c.execute("delete from sessions where token=%s", (sid(),))
    session.clear()
    return redirect("/login")


def stats(c, days):
    records = c.execute(
        """select m.id,m.created,m.destination,m.sender,m.purpose,m.state,m.parts,m.ceiling,m.snapshot->>'country' as country,m.currency,e.status,
      exists(select 1 from attempts a where a.job=m.id and a.outcome='accepted') as accepted,
      (select max(h.stamp)-m.created from history h where h.job=m.id and event='delivered') as latency
      from messages m join exposure e on e.job=m.id where created>=current_date-(%s::int-1) order by created desc""",
        (days,),
    ).fetchall()
    date = now().date()
    trend = Counter(r["created"].date() for r in records)
    total = len(records)
    delivered = sum(r["state"] == "delivered" for r in records)
    accepted = sum(r["accepted"] for r in records)
    spent = sum(
        (r["ceiling"] for r in records if r["status"] == "committed"), Decimal(0)
    )
    reserved = sum(
        (r["ceiling"] for r in records if r["status"] == "reserved"), Decimal(0)
    )
    rate = f"{delivered / accepted * 100:.2f}%" if accepted else "N/A"
    series = [
        (date - timedelta(days=i), trend[date - timedelta(days=i)])
        for i in reversed(range(days))
    ]
    peak = max(1, max(trend.values(), default=1))
    states = Counter(r["state"] for r in records)
    latency = sorted(
        r["latency"].total_seconds() for r in records if r["latency"] is not None
    )
    return dict(
        rows=records,
        total=total,
        accepted=accepted,
        delivered=delivered,
        rate=rate,
        spent=spent,
        reserved=reserved,
        series=series,
        peak=peak,
        states=states,
        attention=sum(
            states[k] for k in ("failed", "rejected", "unknown", "partial", "held")
        ),
        latency=round(latency[int(0.95 * (len(latency) - 1))], 3) if latency else "N/A",
        optouts=first(c, "select count(*) n from permissions where suppressed")["n"],
    )


def export_report(s, kind, days):
    if kind == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "Date UTC",
                "Destination",
                "Country",
                "Sender",
                "Purpose",
                "State",
                "Parts",
                "Currency",
                "Estimate",
                "Exposure",
            ]
        )
        for r in s["rows"]:
            fields = [
                r["created"].isoformat(),
                mask(r["destination"]),
                r["country"],
                r["sender"],
                r["purpose"],
                r["state"],
                r["parts"],
                r["currency"],
                r["ceiling"],
                r["status"],
            ]
            writer.writerow(
                [
                    (
                        "'" + str(x)
                        if str(x).lstrip().startswith(("=", "+", "-", "@"))
                        else str(x)
                    )
                    for x in fields
                ]
            )
        body = out.getvalue().encode("utf-8-sig")
    else:
        from reportlab.pdfgen.canvas import Canvas

        f = io.BytesIO()
        pdf = Canvas(f, pagesize=(595, 842))
        pdf.setTitle("Jampa Messaging | Usage")
        pdf.setFillColorRGB(0.04, 0.15, 0.22)
        pdf.rect(0, 710, 595, 132, fill=1, stroke=0)
        pdf.setFillColorRGB(1, 1, 1)
        pdf.setFont("Helvetica-Bold", 22)
        pdf.drawString(42, 765, "Jampa Messaging   /   Usage summary")
        pdf.setFont("Helvetica", 12)
        pdf.drawString(
            42, 734, ORGS[g.org] + f"    |    {days} days    |    Simulation only"
        )
        pdf.setFillColorRGB(0.04, 0.15, 0.22)
        for i, (name, value) in enumerate(
            [
                ("Cutoff UTC", now().strftime("%Y-%m-%d %H:%M")),
                ("Messages", s["total"]),
                ("Provider accepted", s["accepted"]),
                ("Delivered", s["delivered"]),
                ("Confirmed delivery", s["rate"]),
                ("Committed estimate", f"USD {s['spent']:.2f}"),
                ("Reserved", f"USD {s['reserved']:.2f}"),
                *s["states"].items(),
            ]
        ):
            pdf.drawString(42, 668 - 25 * i, name.title())
            pdf.drawRightString(550, 668 - 25 * i, str(value))
        pdf.save()
        body = f.getvalue()
    response = make_response(body)
    response.mimetype = "text/csv" if kind == "csv" else "application/pdf"
    response.headers["Content-Disposition"] = (
        f"attachment; filename=jampa-{days}d.{kind}"
    )
    return response


@app.get("/")
def home():
    return redirect("/overview")


@app.get("/<page>")
def view(page):
    if page not in g.nav:
        abort(403)
    days = request.args.get("days", 7, type=int)
    if days not in (7, 30, 90):
        abort(400)
    q = request.args.get("q", "")[:80].strip()
    data = dict(
        page=page,
        fields=audience.FIELDS,
        days=days,
        q=q,
        cutoff=now(),
        title=titles.get(page, page.title()),
    )
    with identity() as auth, g.core.tx() as c:
        if page == "security":
            return security.dashboard(c, auth, data)
        if page in ("studio", "inbox"):
            return studio.view(c, data)
        if page == "integrations":
            return developer.console(c, data)
        if page == "billing":
            return finance.dashboard(c, data)
        data["tenant"] = first(c, "select * from tenants")
        if page in ("overview", "reports", "billing", "messages"):
            s = stats(c, days)
            data.update(s)
            if page == "reports" and request.args.get("export") in ("pdf", "csv"):
                fmt = request.args["export"]
                log(auth, g.org, g.user, "Exported masked report", fmt)
                return export_report(s, fmt, days)
            if page == "messages":
                state = request.args.get("state", "")
                data["state"] = state
                data["rows"] = [
                    r
                    for r in s["rows"]
                    if (not state or state == r["state"])
                    and q.lower()
                    in (
                        " ".join(
                            [
                                str(r["id"]),
                                r["sender"],
                                mask(r["destination"]),
                                r["country"],
                            ]
                        )
                    ).lower()
                ]
            data["pending"] = first(
                c, "select count(*) n from drafts where status='pending'"
            )["n"]
            data["issues"] = first(
                c, "select count(*) n from cases where status!='resolved'"
            )["n"]
        if page in ("contacts", "campaigns", "approvals"):
            if page != "approvals":
                data["contacts"] = c.execute(
                    """select x.*,coalesce(p.suppressed,false) as suppressed, p.valid_until>now() as authorized from contacts x left join permissions p on x.phone=p.destination and p.purpose='service' and p.sender='JAMPA' and p.template='notice'
                  where concat_ws(' ',x.phone,label,category,profile::text) ilike %s order by label""",
                    ("%" + q + "%",),
                ).fetchall()
            if page == "contacts" and request.args.get("import"):
                data["batch"] = first(
                    c,
                    "select * from imports where id::text=%s and actor=%s and expires>now()",
                    request.args["import"],
                    g.user,
                )
                if not data["batch"]:
                    abort(404)
            if page != "contacts":
                data["drafts"] = c.execute(
                    "select * from drafts order by created desc"
                ).fetchall()
                for d in data["drafts"]:
                    d["text"] = g.core.box.decrypt(bytes(d["body"])).decode()
                data["samples"] = {
                    x["phone"]: x["label"]
                    for x in c.execute("select phone,label from contacts")
                }
                data["templates"] = [
                    (r["title"], g.core.box.decrypt(bytes(r["body"])).decode())
                    for r in c.execute("select * from snippets order by title")
                ]
                if page == "campaigns" and request.args.get("copy"):
                    data["copy"] = next(
                        (
                            x
                            for x in data["drafts"]
                            if str(x["id"]) == request.args["copy"]
                        ),
                        None,
                    )
                    if not data["copy"]:
                        abort(404)
        if page == "team":
            data["team"] = auth.execute(
                "select login,role,active,password is not null as joined from members where tenant=%s order by login",
                (g.org,),
            ).fetchall()
        if page == "support":
            data["cases"] = c.execute(
                "select * from cases where concat_ws(' ',kind,subject,status,priority,owner) ilike %s order by created desc",
                ("%" + q + "%",),
            ).fetchall()
        if page == "audit":
            data["events"] = auth.execute(
                "select * from events where tenant=%s and concat_ws(' ',actor,action,subject) ilike %s order by id desc limit 300",
                (g.org, "%" + q + "%"),
            ).fetchall()
        if page in ("routes", "senders"):
            data["routes"] = c.execute("select * from routes order by code").fetchall()
        if page == "organizations":
            data["orglist"] = auth.execute(
                "select tenant,enabled from jampa.tenants order by tenant"
            ).fetchall()
        if page == "controls":
            data["changes"] = auth.execute(
                "select * from changes where tenant=%s order by created desc", (g.org,)
            ).fetchall()
            data["reviews"] = c.execute(
                "select * from review order by deadline"
            ).fetchall()
    return render_template("page.html", **data)


@app.get("/messages/<uuid:job>")
def detail(job):
    if "messages" not in g.nav:
        abort(403)
    with g.core.tx() as c:
        row = first(
            c,
            "select id,state,destination,created,parts,route,version,sender,purpose,ceiling,encoding from messages where id=%s",
            job,
        )
        if not row:
            abort(404)
        events = c.execute(
            "select event,stamp from history where job=%s order by seq", (job,)
        ).fetchall()
        parts = c.execute(
            "select part,units,status from parts where job=%s order by part", (job,)
        ).fetchall()
    return render_template(
        "detail.html",
        row=row,
        events=events,
        parts=parts,
        title="Delivery details",
        page="messages",
    )


def read_csv(c):
    f = request.files.get("file")
    need(f, "Choose a CSV or XLSX file.")
    try:
        return audience.preview(
            c,
            f.read(5242881),
            f.filename,
            val("phone_col"),
            val("name_col"),
            g.user,
            request.form.get("region", "LR"),
        )
    finally:
        f.close()


def team(auth, op):
    require("owner")
    who = val("user", 48).lower()
    need(
        re.fullmatch("[a-z][a-z0-9_.-]{2,47}", who) and who != g.user,
        "Use a different valid login.",
    )
    if op == "invite":
        role = val("role")
        need(role in ROLES[1:], "Invalid role.")
        code = secrets.token_urlsafe(32)
        added = first(
            auth,
            "insert into members(login,tenant,role,invite,deadline) values(%s,%s,%s,%s,now()+interval '24 hours') on conflict do nothing returning login",
            who,
            g.org,
            role,
            digest(code),
        )
        need(added, "Login unavailable.")
        log(auth, g.org, g.user, "Invited member", who)
        return render_template(
            "invite.html", page="team", title="Invitation created", code=code, user=who
        )
    if op == "role":
        role = val("role")
        need(role in ROLES[1:], "Invalid role.")
        ok = first(
            auth,
            "update members set role=%s,version=version+1 where login=%s and tenant=%s and role!='owner' returning login",
            role,
            who,
            g.org,
        )
    else:
        ok = first(
            auth,
            "update members set active=false,version=version+1,invite=null where login=%s and tenant=%s and role!='owner' returning login",
            who,
            g.org,
        )
    need(ok, "Unknown member.")
    log(auth, g.org, g.user, op, who)
    return redirect("/team")


def control(auth, op):
    require("admin")
    if op == "resume":
        x = first(
            auth,
            "select * from changes where tenant=%s and id::text=%s and decision='pending' for update",
            g.org,
            val("id"),
        )
        need(
            x and x["kind"] in ("tenant", "route") and x["requested"] != g.user,
            "A different administrator must review this change.",
        )
        decision = val("decision")
        need(decision in ("resume", "keep stopped"), "Invalid decision.")
        if decision == "resume":
            if x["kind"] == "tenant":
                auth.execute(
                    "update jampa.tenants set enabled=true where tenant=%s", (g.org,)
                )
            else:
                ok = first(
                    auth,
                    "update jampa.routes set healthy=true where tenant=%s and code=%s and approved and valid_until>now() returning code",
                    g.org,
                    x["target"],
                )
                need(ok, "Route is no longer approved.")
        auth.execute(
            "update changes set reviewer=%s,decision=%s where id=%s",
            (g.user, decision, x["id"]),
        )
        log(auth, g.org, g.user, decision, x["target"])
        return redirect("/controls")
    kind = val("kind")
    reason = val("reason", 300)
    target = val("target")
    if kind == "platform":
        need(target == "all", "Invalid platform stop.")
        for org in sorted(ORGS):
            auth.execute(
                "update jampa.tenants set enabled=false where tenant=%s", (org,)
            )
            auth.execute(
                "update changes set decision='superseded' where tenant=%s and kind='tenant' and decision='pending'",
                (org,),
            )
            auth.execute(
                "insert into changes(tenant,kind,target,requested,reason) values(%s,'tenant',%s,%s,%s)",
                (org, org, g.user, reason),
            )
            log(auth, org, g.user, "Platform stop", org)
        return redirect("/controls")
    if kind == "tenant":
        need(target == g.org, "Switch workspaces before stopping this tenant.")
        auth.execute("update jampa.tenants set enabled=false where tenant=%s", (g.org,))
    elif kind == "route":
        need(
            first(
                auth,
                "update jampa.routes set healthy=false where tenant=%s and code=%s and approved returning code",
                g.org,
                target,
            ),
            "Invalid route.",
        )
    else:
        abort(403)
    auth.execute(
        "update changes set decision='superseded' where tenant=%s and kind=%s and target=%s and decision='pending'",
        (g.org, kind, target),
    )
    auth.execute(
        "insert into changes(tenant,kind,target,requested,reason) values(%s,%s,%s,%s,%s)",
        (g.org, kind, target, g.user, reason),
    )
    log(auth, g.org, g.user, "Stopped " + kind, target)
    return redirect("/controls")


def campaigns(c, auth, op):
    if op == "template":
        require("operator", "owner")
        c.execute(
            "insert into snippets(title,body) values(%s,%s) on conflict (tenant,title) do update set body=excluded.body",
            (val("title", 80), g.core.box.encrypt(val("body", 459).encode())),
        )
        return "campaigns", "Template saved"
    if op == "draft":
        require("operator", "owner")
        body = val("body", 459)
        title = val("title", 80)
        when = val("due", 32, True)
        try:
            due = (
                datetime.strptime(when, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
                if when
                else now()
            )
        except ValueError:
            raise Denied("Use a valid schedule.") from None
        need(
            now() - timedelta(minutes=1) <= due < now() + timedelta(days=7),
            "Choose a time within seven days.",
        )
        phones = request.form.getlist("phone")
        if request.form.get("group"):
            phones += [
                r["phone"]
                for r in c.execute(
                    "select phone from contacts where category=%s", (val("group"),)
                )
            ]
        rows = preview(g.core, c, body, phones)
        price = sum(Decimal(row["cost"]) for row in rows if "cost" in row)
        snap = {
            "scheduled": bool(when),
            "rows": rows,
            "total": str(price),
            "charge": str(
                sum(Decimal(r["charge"]["total"]) for r in rows if "charge" in r)
            ),
            "currency": money.terms(c)["currency"],
            "versions": {g.user: g.version},
        }
        c.execute(
            """insert into drafts(title,body,author,status,snapshot,due,expires) values(%s,%s,%s,'draft',%s,%s,%s)""",
            (
                title,
                g.core.box.encrypt(body.encode()),
                g.user,
                Jsonb(snap),
                due,
                due + timedelta(hours=1),
            ),
        )
        return (
            "campaigns",
            "Preview saved. Review the recipients before requesting approval.",
        )
    d = first(c, "select * from drafts where id::text=%s for update", val("id"))
    if not d:
        abort(404)
    state = d["status"]
    note = val("note", 300, True)
    snap = d["snapshot"]
    dest = "approvals" if g.role == "approver" else "campaigns"
    if op == "submit":
        require("operator", "owner")
        need(
            d["author"] == g.user
            and state == "draft"
            and Decimal(snap["total"]) > 0
            and d["expires"] > now(),
            "Only the author can submit an eligible, unexpired draft.",
        )
        state = "pending"
    elif op in ("approve", "reject"):
        require("approver", "owner")
        need(
            state == "pending" and g.user != d["author"] and now() < d["expires"],
            "A different active approver and unexpired request are required.",
        )
        need(op == "approve" or note, "Enter a reason for rejection.")
        state = "approved" if op == "approve" else "rejected"
        snap["versions"][g.user] = g.version
        c.execute(
            "update drafts set reviewer=%s,snapshot=%s where id=%s",
            (g.user, Jsonb(snap), d["id"]),
        )
        dest = "approvals"
    elif op == "pause":
        require("owner", "approver")
        need(state == "approved", "Approval required.")
        state = "paused"
    elif op == "resume_batch":
        require("owner", "approver")
        need(
            state == "paused" and g.user == d["reviewer"],
            "The original approver must resume.",
        )
        state = "approved"
    elif op == "cancel":
        require("owner", "operator")
        need(
            (g.role == "owner" or g.user == d["author"])
            and state in ("draft", "approved", "pending", "paused"),
            "Cannot cancel this item.",
        )
        state = "cancelled"
    elif op == "simulate":
        require("owner", "operator")
        count = dispatch(c, g.core, d, auth)
        return dest, f"{count} simulated deliveries recorded."
    else:
        abort(403)
    c.execute("update drafts set status=%s,note=%s where id=%s", (state, note, d["id"]))
    return dest, "Campaign " + state


@app.post("/action/<op>")
def action(op):
    with identity() as auth:
        user = first(
            auth, "select * from members where login=%s and active for share", g.user
        )
        if not user or user["version"] != session["version"]:
            abort(403)
        g.version = user["version"]
        if op == "switch":
            require("admin", "support")
            org = val("org")
            need(org in ORGS, "Unknown workspace.")
            session["workspace"] = org
            session["csrf"] = secrets.token_urlsafe()
            log(auth, org, g.user, "Opened workspace")
            return redirect("/overview")
        if op == "revoke_all":
            auth.execute("delete from sessions where login=%s", (g.user,))
            log(auth, g.org, g.user, "Revoked sessions")
            session.clear()
            return redirect("/login")
        if op in ("stop", "resume"):
            return control(auth, op)
        if op in ("invite", "role", "disable"):
            return team(auth, op)
        if op in ("request_grant", "grant"):
            if op == "grant":
                require("admin")
                x = first(
                    auth,
                    "select * from changes where tenant=%s and kind='permission' and decision='pending' and id::text=%s for update",
                    g.org,
                    val("id"),
                )
                need(x and x["requested"] != g.user, "Invalid request.")
                decision = val("decision")
                need(decision in ("approve", "reject"), "Invalid decision.")
                phone = x["target"]
                auth.execute(
                    "update changes set decision=%s,reviewer=%s where id=%s",
                    (decision, g.user, x["id"]),
                )
                if decision == "reject":
                    log(auth, g.org, g.user, "Rejected test permission", mask(phone))
                    return redirect("/controls")
            else:
                require("owner", "operator")
                phone = normalize(val("phone"))
            need(
                g.org == "school" and re.fullmatch(r"[+]120255501[0-9]{2}", phone),
                "Only synthetic school test contacts are allowed.",
            )
            # Use the control transaction for both review and grant. A second
            # core connection would contend with the permission trigger.
            auth.execute(
                "select pg_advisory_xact_lock(hashtextextended(%s,0))", (g.org,)
            )
            contact = first(
                auth,
                "select evidence from jampa.contacts where tenant=%s and phone=%s",
                g.org,
                phone,
            )
            need(contact and contact["evidence"], "Missing contact evidence.")
            need(
                not first(
                    auth,
                    "select destination from jampa.permissions where tenant=%s and destination=%s",
                    g.org,
                    phone,
                ),
                "Existing or suppressed grant.",
            )
            if op == "grant":
                need(
                    x["reason"] == contact["evidence"],
                    "Contact evidence changed. Reject this request.",
                )
                auth.execute(
                    """insert into jampa.permissions values(%s,%s,'US','fixture','JAMPA','service','notice',now()+interval '1 day',false,%s)""",
                    (g.org, phone, "999850" + phone[-2:]),
                )
                log(auth, g.org, g.user, "Approved test permission", mask(phone))
                return redirect("/controls")
            need(
                first(
                    auth,
                    "insert into changes(tenant,kind,target,requested,reason) values(%s,'permission',%s,%s,%s) on conflict do nothing returning id",
                    g.org,
                    phone,
                    g.user,
                    contact["evidence"],
                ),
                "Already pending.",
            )
            log(auth, g.org, g.user, "Requested test permission", mask(phone))
            flash("Submitted for admin review.")
            return redirect("/contacts")
        if op == "suppress":
            require("owner", "operator")
            phone = normalize(val("phone"))
            need(
                first(
                    auth,
                    "select tenant from jampa.permissions where tenant=%s and destination=%s",
                    g.org,
                    phone,
                ),
                "No active grant.",
            )
            with g.core.tx() as c:
                studio.incoming(
                    c, g.core, "manual-" + secrets.token_hex(16), phone, "STOP"
                )
            log(auth, g.org, g.user, "Opt-out", mask(phone))
            return redirect("/contacts")
        with g.core.tx() as c:
            if op.startswith("security_"):
                return security.manage(c, auth, op[9:], val)
            if op.startswith("studio_"):
                return studio.manage(c, auth, op[7:], val)
            if op.startswith("api_"):
                require("owner", "developer")
                return developer.manage(c, op[4:])
            if op.startswith("money_"):
                require("admin", "owner", "finance")
                result = finance.action(c, op[6:], val)
                log(auth, g.org, g.user, op, request.form.get("id", ""))
                flash(result)
                return redirect("/billing")
            dest = "contacts"
            msg = "Changes saved"
            if op in ("contact", "delete", "upload", "import"):
                require("owner", "operator")
                if op == "contact":
                    phone = normalize(val("phone"))
                    c.execute(
                        """insert into contacts(phone,label,category,evidence,profile) values(%s,%s,%s,%s,%s)
                      on conflict(tenant,phone) do update set label=excluded.label,category=excluded.category,evidence=excluded.evidence,profile=contacts.profile||excluded.profile""",
                        (
                            phone,
                            val("label", 80),
                            val("category", 50),
                            val("evidence"),
                            Jsonb(audience.profile(request.form)),
                        ),
                    )
                elif op == "delete":
                    c.execute(
                        "delete from contacts where phone=%s",
                        (normalize(val("phone")),),
                    )
                elif op == "upload":
                    dest = "contacts?import=" + str(read_csv(c))
                    msg = "Preview ready. No contacts have been added."
                else:
                    added = audience.commit(
                        c, val("id"), g.user, val("category", 50), val("evidence")
                    )
                    msg = f"{added} contacts imported. New numbers require separate sending permission."
            elif op == "ticket":
                kind = val("kind")
                need(
                    kind
                    in (
                        "Incident",
                        "Dispute",
                        "Complaint",
                        "Sender ID",
                        "Verification",
                        "Support",
                        "Integration",
                    ),
                    "Unknown case type.",
                )
                priority = val("priority")
                need(priority in ("Routine", "Urgent", "Critical"), "Invalid priority.")
                c.execute(
                    """insert into cases(kind,subject,notes,opened_by,priority,due) values(%s,%s,%s,%s,%s,%s)""",
                    (
                        kind,
                        val("subject"),
                        val("notes", 1200),
                        g.user,
                        priority,
                        now()
                        + timedelta(
                            hours={"Routine": 48, "Urgent": 8, "Critical": 1}[priority]
                        ),
                    ),
                )
                dest = "support"
                msg = "Case opened in this workspace."
            elif op == "reply":
                require("admin", "support")
                status = val("status")
                need(status in ("assigned", "resolved"), "Invalid status.")
                need(
                    first(
                        c,
                        "update cases set status=%s,owner=%s,response=%s where id::text=%s returning id",
                        status,
                        g.user,
                        val("response", 1200),
                        val("id"),
                    ),
                    "Case unavailable.",
                )
                dest = "support"
                msg = "Case updated."
            else:
                dest, msg = campaigns(c, auth, op)
            log(auth, g.org, g.user, op, request.form.get("id", ""))
            flash(msg)
            return redirect("/" + dest)


def schedule():
    """Only explicitly scheduled approvals run without a manual click."""
    for org in ORGS:
        core = lab(org)
        with identity() as auth, core.tx() as c:
            money.maintenance(c)
            developer.tick(c, core)
            studio.tick(c, auth, core)
            c.execute(
                "update drafts set status='expired' where expires<=now() and status in ('pending','approved','paused','draft')"
            )
            for d in c.execute(
                """select * from drafts where status='approved' and due<=now() and snapshot->>'scheduled'='true' order by due for update"""
            ).fetchall():
                try:
                    with c.transaction():
                        dispatch(c, core, d, auth)
                    log(auth, org, "scheduler", "Dispatched", d["id"])
                except Denied as e:
                    c.execute(
                        "update drafts set status='paused',note=%s where id=%s",
                        (str(e), d["id"]),
                    )
                    log(auth, org, "scheduler", "Paused", d["id"])


if __name__ == "__main__":

    def loop():
        while True:
            time.sleep(10)
            try:
                schedule()
            except Exception:
                app.logger.error(
                    "Scheduled simulation paused. Check local database availability."
                )

    threading.Thread(target=loop, daemon=True).start()
    app.run(host="127.0.0.1", port=5086, debug=False, use_reloader=False)
