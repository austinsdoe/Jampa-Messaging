"""Campaign snapshots, local-time schedules, approval and resumable simulator."""

import json, re
from datetime import datetime, date, timedelta, timezone
from decimal import Decimal as D
from psycopg.types.json import Jsonb
from core.engine import first, need, Denied, plan, audit
from .store import Bound, digest, log, now
from .audience import zone
from . import developer, money

AUTO = ("birthday", "anniversary")
ACTIVE = ("scheduled", "running", "paused")
UTC = timezone.utc
VARIABLE = re.compile(r"\{(name|company|county|tag|group)\}")


def safe(text):
    need(
        0 < len(text) <= 459
        and not re.search(
            r"[{}]|https?:|www\.|\b\w+\.[a-z]{2,}\b", VARIABLE.sub("", text), re.I
        ),
        "Use approved variables and omit links.",
    )


def render(body, x):
    safe(body)
    values = dict(x["profile"], name=x["label"], group=x["category"])

    def value(m):
        v = values.get(m[1])
        need(v, "Missing " + m[1])
        return v

    rendered = VARIABLE.sub(value, body)
    need(not re.search("[{}]", rendered), "Unsafe substitution")
    safe(rendered)
    return rendered


def localize(local, tz):
    a = local.replace(tzinfo=tz, fold=0)
    b = local.replace(tzinfo=tz, fold=1)
    need(
        a.utcoffset() == b.utcoffset()
        and a.astimezone(UTC).astimezone(tz).replace(tzinfo=None) == local,
        "Select a unique local time outside daylight saving transitions.",
    )
    return a.astimezone(UTC)


def schedule(start, repeat, count, end, timezone_name):
    need(repeat in ("once", "daily", "weekly", *AUTO), "Invalid trigger.")
    tz = zone(timezone_name)
    try:
        current = now()
        local = (
            datetime.strptime(start, "%Y-%m-%dT%H:%M")
            if start
            else current.astimezone(tz).replace(tzinfo=None)
        )
        n = int(count) if repeat != "once" else 1
        until = date.fromisoformat(end) if repeat != "once" else local.date()
        need(
            1 <= n <= 366
            and local.date() <= until <= local.date() + timedelta(days=366),
            "Choose a valid end within one year and 1 to 366 runs.",
        )
        times = []
        for i in range(n):
            point = local + timedelta(days=i * (7 if repeat == "weekly" else 1))
            if point.date() > until:
                break
            times.append(localize(point, tz))
        need(
            current - timedelta(minutes=1) <= times[0] <= current + timedelta(days=366),
            "Choose a future start within one year.",
        )
        return [dt.isoformat() for dt in times]
    except Denied:
        raise
    except (ValueError, OverflowError):
        raise Denied("Check the start, repeat limit and end date.") from None


def recipient_zone(x):
    region = x["profile"].get("zone")
    if not region:
        if x["phone"].startswith("+231"):
            region = "Africa/Monrovia"
        elif x["phone"].startswith("+120255501"):
            region = "America/New_York"
    need(region, "Recipient time zone unknown.")
    return zone(region)


def matches(x, p, when):
    for field in ("category", "county", "tag"):
        actual = x.get(field) or x["profile"].get(field, "")
        if p.get(field) and p[field].casefold() != actual.casefold():
            return False
    if p.get("phone") and p["phone"] != x["phone"]:
        return False
    if p["repeat"] in AUTO:
        key = x["profile"].get(p["repeat"])
        if not key:
            return False
        local = when.astimezone(recipient_zone(x)).date()
        origin = date.fromisoformat(key)
        return origin < local and (origin.month, origin.day) == (local.month, local.day)
    return True


def quote(c, core, x, body, t):
    text = render(body, x)
    enc, parts = plan(text)
    tenant, r, _, base = core.choose(
        c, x["phone"], "JAMPA", "service", "notice", len(parts), "sim", D("100")
    )
    q = money.quote(t, r["buy"], r["sell"], len(parts))
    return dict(
        hash=digest(text),
        encoding=enc,
        parts=len(parts),
        total=str(q["total"]),
        base=str(base),
        route=r["code"],
        policy=digest(json.dumps(r, sort_keys=True)),
        revision=tenant["revision"],
        zone=str(recipient_zone(x)),
    )


def load(c, ref):
    r = first(
        c,
        """select w.*,s.title,s.author,s.policy,s.version,v.body,v.state template_state,s.state series_state
    from waves w join series s on s.id=w.parent join content_versions v on v.id=s.version where w.id::text=%s""",
        str(ref),
    )
    need(r, "Campaign not found.")
    return r


def live(c, auth, user, roles):
    a = first(
        auth,
        "select role,version from members where tenant=%s and active and login=%s for share",
        c.info.user,
        user,
    )
    need(a and a["role"] in roles, "Team access changed.")
    return a["version"]


def snapshot(c, core, parent, index, reviewer=None, revision=None):
    s = first(
        c,
        "select s.*,v.body from series s join content_versions v on s.version=v.id where s.id=%s",
        parent,
    )
    p = s["policy"]
    due = datetime.fromisoformat(p["times"][index])
    t = money.terms(c)
    wave = first(
        c,
        """insert into waves(parent,occurrence,due,expires,currency,terms,reviewer,reviewer_version,state)
    values(%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
        parent,
        index,
        due,
        due + timedelta(hours=24),
        t["currency"],
        t["version"],
        reviewer,
        revision,
        "scheduled" if reviewer else "draft",
    )["id"]
    body = core.box.decrypt(bytes(s["body"])).decode()
    contacts = c.execute("select * from contacts order by phone").fetchall()
    rows = []
    for x in contacts:
        try:
            if not matches(x, p, due):
                continue
            q = quote(c, core, x, body, t)
            rows.append((wave, x["phone"], Jsonb(q), "ready", ""))
        except Denied as e:
            rows.append((wave, x["phone"], Jsonb({}), "excluded", str(e)))
        need(len(rows) <= 10000, "Select a group of at most 10,000 contacts.")
    with c.cursor() as cur:
        cur.executemany(
            "insert into targets(wave,phone,snapshot,state,reason) values(%s,%s,%s,%s,%s)",
            rows,
        )
    return wave


def make(c, core, auth, user, title, version, p):
    v = first(
        c,
        "select * from content_versions where id::text=%s and state='approved' and keyword is null",
        version,
    )
    need(v, "Select an approved outbound template.")
    p["author_version"] = live(c, auth, user, ("owner", "operator"))
    p["terms"] = money.terms(c)["version"]
    p["budget"] = str(money.number(p["budget"]))
    p["currency"] = money.terms(c)["currency"]
    need(
        0 <= p["start"] < p["stop"] <= 24 and 1 <= p["daily"] <= 10,
        "Check allowed hours or daily cap.",
    )
    parent = first(
        c,
        "insert into series(title,version,author,policy) values(%s,%s,%s,%s) returning id",
        title,
        v["id"],
        user,
        Jsonb(p),
    )["id"]
    return snapshot(c, core, parent, 0)


def totals(c, w):
    return first(
        c,
        """select count(*) n, count(*) filter(where state='ready') ready,
    coalesce(sum((snapshot->>'total')::numeric) filter(where state='ready'),0) estimate
    from targets where wave=%s""",
        w["id"],
    )


def spent(c, parent):
    return first(
        c,
        """select coalesce(sum((t.snapshot->>'total')::numeric),0) total from targets t join waves w on t.wave=w.id where w.parent=%s and t.job is not null""",
        parent,
    )["total"]


def validate(c, auth, w):
    p = w["policy"]
    need(
        w["series_state"] == "active" and w["template_state"] == "approved",
        "Template or series inactive.",
    )
    need(
        live(c, auth, w["author"], ("owner", "operator")) == p["author_version"],
        "Author access changed.",
    )
    if w["reviewer"]:
        need(
            live(c, auth, w["reviewer"], ("owner", "approver"))
            == w["reviewer_version"],
            "Reviewer access changed.",
        )
    t = money.terms(c)
    money.valid(t)
    need(
        t["version"] == w["terms"] == p["terms"] and w["expires"] > now(),
        "Pricing changed or approval expired. Create a new series.",
    )
    data = totals(c, w)
    need(data["ready"] or p["repeat"] in AUTO, "No eligible recipients.")
    need(
        spent(c, w["parent"]) + data["estimate"] <= D(p["budget"]),
        "Series budget exceeded.",
    )
    return t


def transition(c, auth, w, user, role, op, note):
    state = w["state"]
    writer = role == "owner" or (role == "operator" and user == w["author"])
    reviewer = role in ("owner", "approver")
    if op == "submit":
        need(writer and state == "draft", "Only the author or owner may submit.")
        validate(c, auth, w)
        state = "pending"
    elif op in ("approve", "reject"):
        need(
            reviewer and state == "pending" and user != w["author"],
            "An independent approver is required.",
        )
        if op == "reject":
            need(note, "Explain rejection.")
            state = "rejected"
        else:
            validate(c, auth, w)
            state = "scheduled"
        c.execute(
            "update waves set reviewer=%s,reviewer_version=%s where id=%s",
            (user, live(c, auth, user, ("owner", "approver")), w["id"]),
        )
    elif op == "pause":
        need(
            (reviewer or writer) and state in ("scheduled", "running"), "Cannot pause."
        )
        state = "paused"
    elif op == "resume":
        need(
            reviewer and state == "paused" and w["reviewer"] == user,
            "Original reviewer required.",
        )
        validate(c, auth, w)
        state = "scheduled"
    elif op == "cancel":
        need(writer and state in (*ACTIVE, "draft", "pending"), "Cannot cancel.")
        state = "cancelled"
    else:
        raise Denied("Invalid action.")
    if state in ("cancelled", "rejected"):
        c.execute("update series set state=%s where id=%s", (state, w["parent"]))
        c.execute(
            "update targets set state='cancelled' where wave=%s and state='ready'",
            (w["id"],),
        )
    c.execute("update waves set state=%s,note=%s where id=%s", (state, note, w["id"]))


def deliver(c, core, phone, text, key, cost):
    job = Bound(core, c).submit(key, phone, text, family="batch", max_cost=cost)
    money.flush(c)
    need(developer.run_job(c, core, job), "Simulator capacity unavailable.")
    return job


def step(c, auth, core, w, limit=40):
    t = validate(c, auth, w)
    p = w["policy"]
    if p.get("thread"):
        need(
            first(
                c,
                "select 1 from inbox_sms where id::text=%s and reply is null",
                p["thread"],
            ),
            "Thread already answered.",
        )
    body = core.box.decrypt(bytes(w["body"])).decode()
    for row in c.execute(
        """select * from targets where wave=%s and state='ready'
    and extract(hour from (%s::timestamptz at time zone (snapshot->>'zone'))) >=%s
    and extract(hour from (%s::timestamptz at time zone (snapshot->>'zone'))) <%s
    order by phone limit %s""",
        (w["id"], now(), p["start"], now(), p["stop"], limit),
    ).fetchall():
        phone = row["phone"]
        q = row["snapshot"]
        tz = zone(q["zone"])
        local = now().astimezone(tz)
        need(
            p["start"] <= local.hour < p["stop"] and now() < w["expires"],
            "Sending window closed.",
        )
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        x = first(c, "select * from contacts where phone=%s", phone)
        reason = ""
        if not x or not matches(x, p, w["due"]):
            reason = "Removed or left segment"
        elif (
            first(
                c,
                "select count(*) n from targets where phone=%s and job is not null and processed>=%s",
                phone,
                midnight,
            )["n"]
            >= p["daily"]
        ):
            reason = "Daily cap"
        elif not first(
            c,
            "select 1 from permissions where destination=%s and template='notice' and not suppressed and valid_until>clock_timestamp()+interval '1 second'",
            phone,
        ):
            reason = "Permission withdrawn"
        if reason:
            c.execute(
                "update targets set state='excluded',reason=%s where wave=%s and phone=%s",
                (reason, w["id"], phone),
            )
            continue
        need(
            quote(c, core, x, body, t) == q,
            "Personalization, price or routing changed. Rebuild preview.",
        )
        job = deliver(
            c,
            core,
            phone,
            render(body, x),
            "wave-" + w["id"].hex + "-" + digest(phone)[:20],
            q["base"],
        )
        audit(c, job, "campaign", campaign=str(w["id"]))
        c.execute(
            "update targets set state='sent',job=%s,processed=%s where wave=%s and phone=%s",
            (job, now(), w["id"], phone),
        )
        if p.get("thread"):
            c.execute(
                "update inbox_sms set reply=%s,replied=%s,status='closed' where id::text=%s",
                (job, now(), p["thread"]),
            )
    return "running" if totals(c, w)["ready"] else "completed"


def tick(c, auth, core, limit=40):
    c.execute(
        "update waves set state='expired' where expires<=%s and state in ('pending','draft','paused','scheduled','running')",
        (now(),),
    )
    for row in c.execute(
        "select id from waves where state in ('scheduled','running') and due<=%s order by due",
        (now(),),
    ).fetchall():
        w = load(c, row["id"])
        try:
            with c.transaction():
                state = step(c, auth, core, w, limit)
                c.execute("update waves set state=%s where id=%s", (state, w["id"]))
        except Denied as e:
            c.execute(
                "update waves set state='paused',note=%s where id=%s", (str(e), w["id"])
            )
            log(auth, c.info.user, "scheduler", "Paused broadcast", w["id"])
    # Ordinary repeats require another human decision. Date triggers inherit a bounded policy.
    for r in c.execute(
        """select w.id from waves w join series s on w.parent=s.id where s.state='active' and w.state in ('completed','expired') and not exists(select from waves n where n.parent=w.parent and n.occurrence>w.occurrence)"""
    ).fetchall():
        w = load(c, r["id"])
        p = w["policy"]
        i = w["occurrence"] + 1
        while (
            i < len(p["times"])
            and datetime.fromisoformat(p["times"][i]) + timedelta(days=1) <= now()
        ):
            i += 1
        if i >= len(p["times"]):
            c.execute("update series set state='finished' where id=%s", (w["parent"],))
            continue
        auto = p["repeat"] in AUTO and w["reviewer"]
        if auto and datetime.fromisoformat(p["times"][i]) > now():
            continue
        try:
            with c.transaction():
                snapshot(
                    c,
                    core,
                    w["parent"],
                    i,
                    w["reviewer"] if auto else None,
                    w["reviewer_version"] if auto else None,
                )
        except Denied:
            c.execute("update series set state='stopped' where id=%s", (w["parent"],))
            log(auth, c.info.user, "scheduler", "Stopped invalid repeat", w["parent"])
