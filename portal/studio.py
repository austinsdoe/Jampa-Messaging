"""Loopback two-way messaging and campaign portal."""

import csv, hmac, io, json, re, time
from decimal import Decimal as D
from flask import (
    Blueprint,
    request,
    redirect,
    render_template,
    g,
    abort,
    flash,
    Response,
)
from core.engine import lab, need, Denied, first
from . import broadcast as b, money
from .store import ROOT, log, digest, normalize
from .hooks import sign

bp = Blueprint("inbound", __name__)
CHANNELS = {"school": ("9001", "school-local"), "overseas": ("9002", "overseas-in")}
EDIT = ("owner", "operator")
REVIEW = ("owner", "approver")


def require(*roles):
    if g.role not in roles:
        abort(403)


def signature(org, ts, raw):
    key = hmac.digest((ROOT / "inbound.key").read_bytes(), org.encode(), "sha256")
    return sign(key, ts, raw)


@bp.post("/lab/inbound/<org>")
def callback(org):
    if (
        org not in CHANNELS
        or not request.content_length
        or request.content_length > 4096
    ):
        return {"error": "invalid"}, 400
    raw = request.get_data()
    ts = request.headers.get("X-Jampa-Timestamp", "")
    sig = request.headers.get("X-Jampa-Signature", "")
    if (
        not re.fullmatch("[0-9]{10}", ts)
        or abs(time.time() - int(ts)) > 300
        or not re.fullmatch("[a-f0-9]{64}", sig)
        or not hmac.compare_digest(sig, signature(org, ts, raw))
    ):
        return {"error": "unverified"}, 401
    try:
        data = json.loads(raw)
        need(
            isinstance(data, dict)
            and set(data) == {"number", "account", "phone", "text", "event"}
            and all(
                isinstance(v, str) and v and "\x00" not in v for v in data.values()
            ),
            "Invalid fields.",
        )
        need(CHANNELS[org] == (data["number"], data["account"]), "Unknown channel.")
        core = lab(org)
        with core.tx() as c:
            result = incoming(c, core, data["event"], data["phone"], data["text"])
        return {"id": str(result)}, 200
    except (ValueError, RecursionError):
        return {"error": "invalid_event"}, 400


def incoming(c, core, event, phone, text):
    phone = normalize(phone)
    need(
        re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", event)
        and text.strip()
        and len(text) <= 459,
        "Invalid event or message.",
    )
    fp = digest(json.dumps([phone, text]))
    old = first(c, "select id,fingerprint from inbox_sms where external_id=%s", event)
    if old:
        need(fp == old["fingerprint"], "Conflicting inbound reference.")
        return old["id"]
    word = text.strip().split()[0].upper()
    v = first(
        c, "select * from content_versions where keyword=%s and state='approved'", word
    )
    status = "open" if word in ("HELP", "STOP", "START") or v else "quarantined"
    entry = first(
        c,
        "insert into inbox_sms(external_id,phone,keyword,body,status,fingerprint) values(%s,%s,%s,%s,%s,%s) returning id",
        event,
        phone,
        word[:30],
        core.box.encrypt(text.encode()),
        status,
        fp,
    )["id"]
    if word == "STOP":
        c.execute("select consent_event(%s,'')", (entry,))
        c.execute("update inbox_sms set status='closed' where id=%s", (entry,))
        return entry
    if word == "START":
        c.execute("update inbox_sms set status='pending' where id=%s", (entry,))
        return entry
    if v and text.strip().upper() == word:
        try:
            with c.transaction():
                need(
                    not first(
                        c,
                        "select 1 from inbox_sms where phone=%s and replied>now()-interval '1 hour'",
                        phone,
                    ),
                    "Reply frequency limit",
                )
                need(
                    first(
                        c,
                        "select count(*) n from inbox_sms where replied>now()-interval '24 hours'",
                    )["n"]
                    < 100,
                    "Daily reply limit",
                )
                x = first(c, "select * from contacts where phone=%s", phone)
                need(x, "Unknown contact")
                body = core.box.decrypt(bytes(v["body"])).decode()
                rendered = b.render(body, x)
                need(
                    rendered.strip().upper() != word and len(rendered.split()) > 1,
                    "Loop guard",
                )
                t = money.terms(c)
                q = b.quote(c, core, x, body, t)
                need(
                    D(q["base"]) <= D("0.10")
                    and t["version"] == v["pricing"]
                    and D(q["total"])
                    <= D("0.10") * (D(t["rate"]) if t["currency"] == "LRD" else 1),
                    "Outside approved price",
                )
                job = b.deliver(
                    c, core, phone, rendered, "reply-" + entry.hex, q["base"]
                )
                c.execute(
                    "update inbox_sms set status='closed',reply=%s,replied=clock_timestamp() where id=%s",
                    (job, entry),
                )
        except Denied as e:
            c.execute(
                "update inbox_sms set notes=%s where id=%s",
                ("Automatic reply held. " + str(e), entry),
            )
    return entry


def template(c, op, val):
    if op == "template":
        require(*EDIT)
        body = val("body", 459)
        b.safe(body)
        title = val("title", 80)
        keyword = val("keyword", 16, True).upper() or None
        need(
            not keyword
            or (
                re.fullmatch("[A-Z][A-Z0-9]{1,15}", keyword)
                and keyword not in ("STOP", "START")
                and len(body.split()) > 1
            ),
            "Use a unique keyword and a full reply. STOP and START are reserved.",
        )
        return first(
            c,
            """insert into content_versions(title,revision,body,keyword,author,pricing)
        select %s,coalesce(max(revision),0)+1,%s,%s,%s,%s from content_versions where title=%s returning id""",
            title,
            g.core.box.encrypt(body.encode()),
            keyword,
            g.user,
            money.terms(c)["version"],
            title,
        )["id"]
    require(*REVIEW)
    v = first(
        c,
        "select * from content_versions where id::text=%s and state='pending'",
        val("id"),
    )
    need(v and v["author"] != g.user, "Independent template approval required.")
    note = val("note", 200, True)
    if op == "accept":
        if v["keyword"]:
            need(
                not first(
                    c,
                    "select 1 from content_versions where keyword=%s and title<>%s and state='approved'",
                    v["keyword"],
                    v["title"],
                ),
                "Keyword already assigned.",
            )
        need(
            not first(
                c,
                "select 1 from content_versions where title=%s and revision>%s and state='approved'",
                v["title"],
                v["revision"],
            ),
            "Newer version approved.",
        )
        c.execute(
            "update content_versions set state='superseded' where title=%s and state='approved'",
            (v["title"],),
        )
        state = "approved"
    else:
        need(note, "Include a reason.")
        state = "rejected"
    c.execute(
        "update content_versions set reviewer=%s,state=%s,note=%s where id=%s",
        (g.user, state, note, v["id"]),
    )
    return v["id"]


def manage(c, auth, op, val):
    dest = "studio"
    if op in ("template", "accept", "decline"):
        ref = template(c, op, val)
    elif op == "create":
        require(*EDIT)
        repeat = val("repeat")
        tz = val("zone")
        times = b.schedule(
            val("due", 20, True),
            repeat,
            val("count", 4, True),
            val("end", 12, True),
            tz,
        )
        try:
            p = dict(
                start=int(val("start")), stop=int(val("stop")), daily=int(val("daily"))
            )
        except ValueError:
            raise Denied("Use whole hours and daily limits.") from None
        p.update(
            repeat=repeat,
            times=times,
            tz=tz,
            budget=val("budget"),
            category=val("category", 50, True),
            county=val("county", 80, True),
            tag=val("tag", 80, True),
        )
        thread = val("thread", 40, True)
        if thread:
            x = first(
                c,
                "select * from inbox_sms where id::text=%s and reply is null and keyword not in ('STOP','START')",
                thread,
            )
            need(
                x and repeat == "once",
                "Select an unanswered thread for a single reply.",
            )
            p.update(phone=x["phone"], thread=thread)
        ref = b.make(c, g.core, auth, g.user, val("title", 80), val("version"), p)
        dest = "studio?run=" + str(ref)
    elif op == "incoming":
        require(*EDIT)
        ref = incoming(c, g.core, val("event"), val("phone"), val("text", 459))
        dest = "inbox"
    elif op in ("thread", "renew"):
        require("owner", "operator", "support", "admin")
        x = first(c, "select * from inbox_sms where id::text=%s", val("id"))
        need(x, "Unknown thread.")
        ref = x["id"]
        if op == "renew":
            require("owner")
            evidence = val("evidence")
            need(
                len(evidence) >= 5
                and x["keyword"] == "START"
                and not x["evidence"]
                and first(
                    c,
                    "select 1 from optouts where phone=%s and active and changed<=%s",
                    x["phone"],
                    x["received"],
                ),
                "A fresh START and independent evidence are required.",
            )
            c.execute("select consent_event(%s,%s)", (ref, evidence))
        else:
            status = val("status")
            need(
                status in ("open", "assigned", "pending", "closed"),
                "Invalid thread state.",
            )
            c.execute(
                "update inbox_sms set agent=%s,status=%s,notes=%s where id=%s",
                (g.user, status, val("notes", 500, True), ref),
            )
        dest = "inbox"
    elif op == "end":
        require(*EDIT)
        ref = val("id")
        need(
            first(
                c,
                "update series set state='cancelled' where id::text=%s and state='active' and (author=%s or %s) returning id",
                ref,
                g.user,
                g.role == "owner",
            ),
            "Series unavailable.",
        )
        c.execute(
            "update waves set state='cancelled' where parent::text=%s and state in ('scheduled','running','paused','draft','pending')",
            (ref,),
        )
        c.execute(
            "update targets set state='cancelled' where state='ready' and wave in (select id from waves where parent::text=%s)",
            (ref,),
        )
    else:
        require("owner", "operator", "approver")
        w = b.load(c, val("id"))
        ref = w["id"]
        b.transition(c, auth, w, g.user, g.role, op, val("note", 200, True))
        dest = "studio?run=" + str(ref)
    log(auth, g.org, g.user, "Campaign " + op, ref)
    flash("Saved.")
    return redirect("/" + dest)


def tick(c, auth, core):
    b.tick(c, auth, core)


def report(c):
    return c.execute("""with amounts as (
    select split_part(ref,':',2) job,sum(case when credit='sales' then amount else 0 end) sales,
    sum(case when debit in ('supplier','variable','commission') then amount else 0 end) cost from journal
    where credit='sales' or debit in ('supplier','variable','commission') group by 1)
    select w.id,w.parent,w.due,w.expires,w.state,w.currency,w.occurrence,w.note,w.reviewer,
    s.title,s.author,s.policy,s.state series_state,count(t.phone) audience,
    count(*) filter(where t.state='excluded') excluded,count(t.job) sent,
    count(*) filter(where m.state='delivered') delivered,coalesce(sum(m.parts),0) parts,
    coalesce(sum((t.snapshot->>'total')::numeric) filter(where t.state='ready'),0) remaining,
    coalesce(sum((t.snapshot->>'total')::numeric) filter(where t.job is not null),0) charged,
    coalesce(sum(a.sales),0) sales,coalesce(sum(a.cost),0) cost,coalesce(sum(a.sales-a.cost),0) margin
    from waves w join series s on s.id=w.parent left join targets t on t.wave=w.id left join messages m on m.id=t.job
    left join amounts a on a.job=t.job::text group by w.tenant,w.id,s.tenant,s.id order by w.created desc""").fetchall()


def view(c, data):
    edit = g.role in EDIT
    review = g.role in REVIEW
    finance = g.role in ("owner", "admin", "finance")
    if data["page"] == "inbox":
        rows = c.execute(
            """select *,right(phone,4) suffix from inbox_sms where concat_ws(' ',keyword,agent,status,right(phone,4)) ilike %s order by received desc limit 200""",
            ("%" + data["q"] + "%",),
        ).fetchall()
        for row in rows:
            row["text"] = g.core.box.decrypt(bytes(row["body"])).decode()
        return render_template(
            "inbox.html", **data, edit=edit, channel=CHANNELS[g.org], rows=rows
        )
    rows = report(c)
    if request.args.get("export") == "csv":
        keys = "id title occurrence due state currency audience sent delivered excluded parts charged".split()
        if finance:
            keys += ["sales", "cost", "margin"]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(keys)
        for r in rows:
            writer.writerow(
                [
                    (
                        "'"
                        if k == "title"
                        and str(r[k]).lstrip().startswith(("=", "+", "-", "@"))
                        else ""
                    )
                    + str(r[k])
                    for k in keys
                ]
            )
        return Response(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=campaigns.csv"},
        )
    if request.args.get("live") == "1":
        return {
            "runs": [
                {
                    k: str(x[k])
                    for k in (
                        "id",
                        "state",
                        "sent",
                        "delivered",
                        "audience",
                        "excluded",
                        "charged",
                    )
                }
                for x in rows
            ]
        }
    versions = (
        c.execute("select * from content_versions order by created desc").fetchall()
        if edit or review
        else []
    )
    for v in versions:
        v["text"] = g.core.box.decrypt(bytes(v["body"])).decode()
    selected = None
    targets = []
    if rows:
        selected = next(
            (r for r in rows if str(r["id"]) == request.args.get("run")), rows[0]
        )
        if edit or review:
            w = b.load(c, selected["id"])
            body = g.core.box.decrypt(bytes(w["body"])).decode()
            selected.update(body=body, terms=w["terms"], spent=b.spent(c, w["parent"]))
            targets = c.execute(
                """select t.*,x.label,x.profile,x.category from targets t left join contacts x on x.phone=t.phone where t.wave=%s order by t.phone limit 100""",
                (w["id"],),
            ).fetchall()
            for x in targets:
                try:
                    text = b.render(body, x) if x["label"] else ""
                    x["sample"] = (
                        text
                        if digest(text) == x["snapshot"].get("hash")
                        else "Unavailable or changed"
                    )
                except Denied:
                    x["sample"] = "Changed"
    return render_template(
        "studio.html",
        currency=money.terms(c)["currency"],
        **data,
        edit=edit,
        review=review,
        financial=finance,
        versions=versions,
        rows=rows,
        selected=selected,
        targets=targets,
        thread=request.args.get("thread", ""),
    )
