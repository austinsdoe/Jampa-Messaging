"""Identity signals, incident handling and independently reviewed policy changes."""

import hmac, re
from decimal import Decimal
from flask import request, g, abort, render_template, redirect, flash
from psycopg.types.json import Jsonb
from core.engine import lab, first, need
from .store import ROOT, log
from . import risk


def fingerprint(agent=False):
    source = request.remote_addr or "unknown"
    if agent:
        source += "|" + request.user_agent.string[:512]
    return hmac.digest(
        (ROOT / "session.key").read_bytes(), source.encode(), "sha256"
    ).hex()


def throttle(c):
    return first(
        c,
        """select count(*)>=20 stop from signals where source=%s and kind='Denied'
        and stamp>clock_timestamp()-interval '5 minutes'""",
        fingerprint(),
    )["stop"]


def notice(c, user, kind):
    tenant = user["tenant"] if user else "unknown"
    login = user["login"] if user else "-"
    c.execute(
        "insert into signals(tenant,login,source,kind) values(%s,%s,%s,%s)",
        (tenant, login, fingerprint(), kind),
    )
    if kind in risk.WEIGHTS and tenant not in ("platform", "unknown"):
        with lab(tenant).tx() as db:
            risk.signal(db, kind)


def dashboard(c, auth, data):
    p = first(c, "select * from protection")
    issues = c.execute(
        "select * from safety_cases order by status='resolved', touched desc limit 100"
    ).fetchall()
    summary = first(
        c,
        """select count(*) n,least(100,coalesce(sum(severity+least(10,hits-1)),0)) score
    from safety_cases where status!='resolved'""",
    )
    recent = c.execute("select * from safety_log order by seq desc limit 60").fetchall()
    changes = c.execute(
        "select * from safety_changes order by decision='pending' desc,created desc limit 30"
    ).fetchall()
    members = auth.execute(
        """select m.login,m.role,m.failures,m.locked_until>now() locked,count(s.token) sessions
    from members m left join sessions s on m.login=s.login and s.version=m.version and s.touched>now()-interval '30 minutes' and s.created>now()-interval '12 hours'
    where m.tenant=%s and m.active group by m.login order by m.login""",
        (g.org,),
    ).fetchall()
    signs = auth.execute(
        """select stamp,login,kind from signals where tenant=%s or (%s and tenant in ('platform','unknown'))
    order by stamp desc limit 40""",
        (g.org, g.staff),
    ).fetchall()
    return render_template(
        "security.html",
        **data,
        p=p,
        cases=issues,
        summary=summary,
        recent=recent,
        changes=changes,
        members=members,
        signals=signs,
        usage=risk.usage(c, ""),
        keys=c.execute(
            "select id,label,hint from api_keys where active order by created"
        ).fetchall(),
    )


def parse(val):
    countries = sorted(set(val("countries").upper().replace(",", " ").split()))
    blocked = sorted(set(val("blocked", 400, True).replace(",", " ").split()))
    need(
        countries
        and set(countries) <= {"US", "LR"}
        and len(blocked) <= 20
        and all(re.fullmatch(r"\+[1-9][0-9]{1,7}", x) for x in blocked),
        "Use LR or US and valid dialing prefixes.",
    )
    daily = val("daily")
    need(
        re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,2})?", daily)
        and 0 < Decimal(daily) <= 100000,
        "Invalid spending ceiling.",
    )
    result = dict(countries=countries, blocked=blocked, daily=daily)
    for k, maximum in (("per_number", 100), ("per_prefix", 10000), ("otp", 60)):
        v = val(k)
        need(re.fullmatch("[0-9]{1,5}", v) and 1 <= int(v) <= maximum, "Invalid rate.")
        result[k] = int(v)
    return result


def manage(c, auth, op, val):
    if g.role not in ("owner", "admin"):
        abort(403)
    note = val("reason", 300)
    need(len(note) >= 5, "Add a reason of at least five characters.")
    p = first(c, "select * from protection for update")
    target = g.org
    if op == "freeze":
        c.execute("update protection set frozen=true,revision=revision+1")
        risk.signal(c, "Emergency freeze")
    elif op == "report":
        risk.signal(c, "Abuse report")
    elif op == "sessions":
        target = val("login")
        need(
            target != g.user
            and first(
                auth,
                "select login from members where tenant=%s and login=%s for update",
                g.org,
                target,
            ),
            "Choose another workspace user.",
        )
        auth.execute("delete from sessions where login=%s", (target,))
        auth.execute("update members set version=version+1 where login=%s", (target,))
    elif op == "revoke":
        target = val("id")
        row = first(
            c,
            "update api_keys set active=false where id::text=%s and active returning family",
            target,
        )
        need(row, "Key unavailable.")
        c.execute(
            "update subscriptions set active=false,removed=true where family=%s",
            (row["family"],),
        )
    elif op == "propose":
        need(str(p["revision"]) == val("revision"), "Reload current policy.")
        payload = parse(val)
        payload["frozen"] = val("mode") == "frozen"
        need(val("mode") in ("frozen", "enabled"), "Invalid sending mode.")
        target = first(
            c,
            "insert into safety_changes(author,author_version,revision,payload,reason) values(%s,%s,%s,%s,%s) returning id",
            g.user,
            g.version,
            p["revision"],
            Jsonb(payload),
            note,
        )["id"]
    elif op in ("approve", "reject"):
        if g.role != "admin":
            abort(403)
        target = val("id")
        item = first(
            c,
            "select * from safety_changes where id::text=%s and decision='pending' and created>clock_timestamp()-interval '24 hours'",
            target,
        )
        need(
            item and item["author"] != g.user and p["revision"] == item["revision"],
            "Independent review of a current request is required.",
        )
        if op == "approve":
            need(
                first(
                    auth,
                    "select login from members where login=%s and version=%s and active and (locked_until is null or locked_until<now()) and ((role='owner' and tenant=%s) or role='admin') for share",
                    item["author"],
                    item["author_version"],
                    g.org,
                ),
                "Author access changed.",
            )
            c.execute(
                """update protection set revision=revision+1,countries=%(countries)s,blocked=%(blocked)s,daily=%(daily)s,
                per_number=%(per_number)s,per_prefix=%(per_prefix)s,otp=%(otp)s,frozen=%(frozen)s""",
                item["payload"],
            )
        c.execute(
            "update safety_changes set decision=%s,reviewer=%s where id=%s",
            (op + "d" if op == "approve" else "rejected", g.user, item["id"]),
        )
    elif op in ("investigating", "contained", "resolved"):
        if op == "resolved" and g.role != "admin":
            abort(403)
        target = val("id")
        prior = {
            "investigating": "open",
            "contained": "investigating",
            "resolved": "contained",
        }[op]
        need(
            first(
                c,
                """update safety_cases set status=%s,assignee=%s,touched=clock_timestamp()
        where id::text=%s and status=%s returning id""",
                op,
                g.user,
                target,
                prior,
            ),
            "Review current incident status.",
        )
    else:
        abort(404)
    risk.record(c, g.user, op, target, note)
    log(auth, g.org, g.user, "Security " + op, target)
    flash("Security action recorded.")
    return redirect("/security")
