"""Tenant-scoped accounting. Call only inside Core.tx (per-tenant transaction lock)."""

import csv
import hashlib
import hmac
import io
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, ROUND_HALF_UP, ROUND_DOWN
from psycopg.types.json import Jsonb
from core.engine import first, need, Denied

CC = ("USD", "LRD")
EVENTS = ("submitted", "accepted", "delivered")
SOURCES = ("MTN MoMo", "Orange Money", "Bank")


def now():
    return datetime.now(timezone.utc)


def number(v, places=2, zero=False):
    if places == 0:
        need(
            re.fullmatch(r"[0-9]{1,9}", str(v)) and (zero or D(v) > 0),
            "Invalid whole number.",
        )
        return D(v)
    need(
        re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1," + str(places) + "})?", str(v))
        and (zero or D(v) > 0),
        "Invalid amount or precision.",
    )
    return D(v)


def rounded(v):
    return D(v).quantize(D(".01"), rounding=ROUND_HALF_UP)


def exact(v):
    return D(v).quantize(D(".00000001"), rounding=ROUND_HALF_UP)


def event(c, kind, ref, actor, **data):
    return first(
        c,
        "insert into finance_events(kind,ref,actor,data) values(%s,%s,%s,%s) returning *",
        kind,
        str(ref),
        actor,
        Jsonb(json.loads(json.dumps(data, default=str))),
    )


def get(c, kind, ref):
    return first(
        c, "select * from finance_events where kind=%s and ref=%s", kind, str(ref)
    )


def feed(c, kind):
    return c.execute(
        "select * from finance_events where kind=%s order by seq desc", (kind,)
    ).fetchall()


def terms(c):
    t = first(
        c, "select * from finance_events where kind='terms' order by seq desc limit 1"
    )
    return dict(t["data"], version=t["ref"])


def valid(t):
    need(
        datetime.fromisoformat(t["expires"]) > now(),
        "Expired contract or FX rate. Renew terms.",
    )


def post(c, ref, cc, dr, cr, amount, actor="system"):
    amount = D(amount)
    need(cc in CC and amount > 0 and exact(amount) == amount, "Invalid journal amount.")
    old = first(c, "select * from journal where ref=%s", ref)
    if old:
        need(
            (cc, dr, cr, amount)
            == tuple(old[k] for k in ("currency", "debit", "credit", "amount")),
            "Posting conflict.",
        )
        return False
    c.execute(
        "insert into journal(ref,currency,debit,credit,amount,actor) values(%s,%s,%s,%s,%s,%s)",
        (ref, cc, dr, cr, amount, actor),
    )
    return True


def book(c, cc):
    rows = c.execute(
        """select a,sum(v) v from journal cross join lateral (values (credit,amount),(debit,-amount)) x(a,v) where currency=%s group by a""",
        (cc,),
    )
    b = dict.fromkeys(
        "wallet reserved disputed sales service tax supplier variable commission partner adjustment".split(),
        D(0),
    )
    b.update({x["a"]: x["v"] for x in rows})
    b["margin"] = sum(
        b[k]
        for k in (
            "sales",
            "service",
            "supplier",
            "variable",
            "commission",
            "adjustment",
        )
    )
    return b


def limit(t, cc):
    return D(t["limit"]) if t["currency"] == cc and t["mode"] == "postpaid" else D(0)


def reserve(c, ref, cc, amount):
    if not post(c, "hold:" + ref, cc, "wallet", "reserved", amount):
        return
    need(
        book(c, cc)["wallet"] >= -limit(terms(c), cc),
        "Insufficient available funds or credit.",
    )


def settle(c, ref, used):
    h = first(c, "select * from journal where ref=%s", "hold:" + ref)
    need(h and 0 <= used <= h["amount"], "Invalid capture.")
    old = get(c, "settled", ref)
    if old:
        need(D(old["data"]["used"]) == used, "Conflicting settlement.")
        return
    event(c, "settled", ref, "system", used=used)
    if used:
        post(c, "draw:" + ref, h["currency"], "reserved", "clearing", used)
    if used < h["amount"]:
        post(
            c, "release:" + ref, h["currency"], "reserved", "wallet", h["amount"] - used
        )


def quote(t, buy, sell, n):
    valid(t)
    fx = D(t["rate"]) if t["currency"] == "LRD" else D(1)
    unit = exact(D(sell) * (1 + D(t["markup"])) * fx)
    cost = exact(D(buy) * fx)
    fee = exact(D(t["fee"]) * fx)
    commission = exact(unit * D(t["commission"]))
    need(
        unit > 0 and unit - cost - fee - commission >= unit * D(t["floor"]),
        "Below approved contribution floor.",
    )
    net = rounded(unit * n)
    tax = rounded(net * D(t["tax"]))
    need(net > 0, "Invalid billable value.")
    return dict(
        currency=t["currency"],
        unit=unit,
        cost=cost,
        fee=fee,
        commission=commission,
        net=net,
        tax=tax,
        total=net + tax,
        residual=unit * n - net,
        version=t["version"],
        parts=n,
    )


def invoice(
    c,
    ref,
    user,
    cc,
    label,
    net,
    tax,
    qty=1,
    link="",
    account="service",
    source="wallet",
    **extra,
):
    need(
        net != 0 and net * tax >= 0,
        "Invalid note.",
    )
    row = event(
        c,
        "invoice",
        ref,
        user,
        currency=cc,
        label=label,
        net=net,
        tax=tax,
        total=net + tax,
        quantity=qty,
        link=link,
        due=(now() + timedelta(days=14)).date(),
        **extra,
    )
    for k, v in [(account, net), ("tax", tax)]:
        if v:
            post(
                c,
                k + ":" + ref,
                cc,
                source if v > 0 else k,
                k if v > 0 else source,
                abs(v),
                user,
            )
    return row


def documents(c):
    docs = feed(c, "invoice")
    for cc in CC:
        b = book(c, cc)
        debt = max(D(0), -b["wallet"] - b["reserved"] - b["disputed"])
        for r in docs:
            x = r["data"]
            if x["currency"] != cc:
                continue
            unpaid = min(debt, max(D(0), D(x["total"])))
            debt -= unpaid
            r.update(
                outstanding=unpaid,
                status=("overdue" if str(now().date()) > x["due"] else "open")
                if unpaid
                else ("credit" if D(x["total"]) < 0 else "paid"),
            )
    return docs


def flush(c):
    for r in c.execute("delete from billing_queue returning job").fetchall():
        ref = str(r["job"])
        m = first(
            c,
            """select m.*,e.status,exists(select from attempts a where a.job=m.id) submitted,
        (select count(*) from parts p where p.job=m.id and status='delivered') delivered,
        (select count(*) from parts p where p.job=m.id and status='pending') pending
        from messages m join exposure e on e.job=m.id where m.id=%s""",
            ref,
        )
        lock = get(c, "quote", ref)
        if not lock:
            # Legacy traffic predating the migration is outside the new books.
            if m["created"] < get(c, "terms", "initial")["posted"]:
                continue
            t = terms(c)
            s = m["snapshot"]
            q = quote(t, s["buy"], s["sell"], m["parts"])
            usage = first(
                c,
                """select coalesce(sum((data->>'parts')::int),0) n,coalesce(sum((data->>'usd')::numeric),0) v from finance_events where kind='quote' and posted>=date_trunc('day',now() at time zone 'UTC') at time zone 'UTC'""",
            )
            usd = D(s["sell"]) * m["parts"] * (1 + D(t["markup"]))
            need(
                usage["n"] + m["parts"] <= int(t["quota"])
                and usage["v"] + usd <= D(t["cap"]),
                "Daily reseller limit exceeded.",
            )
            need(
                not any(x["status"] == "overdue" for x in documents(c)),
                "Overdue account. Contact finance.",
            )
            need(
                first(
                    c,
                    "select partner_room(%s,%s,%s) ok",
                    t["partner"],
                    usd,
                    D(t["cap"]),
                )["ok"],
                "Shared reseller cap reached.",
            )
            reserve(c, ref, q["currency"], q["total"])
            event(c, "quote", ref, "system", terms=t, usd=usd, route=m["route"], **q)
        else:
            t = lock["data"]["terms"]
        cc = t["currency"]
        n = m["parts"]
        done = m["status"] == "released"

        def units(rule, m=m, n=n, done=done):
            if rule == "submitted" and m["submitted"]:
                return n
            if m["status"] == "committed":
                if rule == "accepted":
                    return n
                if not m["pending"]:
                    return m["delivered"]
            return 0 if done else None

        buyer = units(t["buyer"])
        carrier = units(t["supplier"])
        for side, count in (("buyer", buyer), ("carrier", carrier)):
            if count is None or get(c, side, ref):
                continue
            event(c, side, ref, "system", units=count)
            if not count:
                if side == "buyer":
                    settle(c, ref, D(0))
                continue
            s = m["snapshot"]
            q = quote_values(t, s, count)
            if side == "carrier":
                post(
                    c, "carrier:" + ref, cc, "supplier", "payable", q["cost"] * count
                ) if q["cost"] else None
                continue
            settle(c, ref, q["total"])
            invoice(
                c,
                ref,
                "system",
                cc,
                "SMS " + m["route"],
                q["net"],
                q["tax"],
                count,
                account="sales",
                source="clearing",
                rate=q["unit"],
                contract=t["version"],
                basis=t["buyer"],
                residual=q["residual"],
            )
            for k, target in [("commission", "partner"), ("fee", "expenses")]:
                if q[k]:
                    post(
                        c,
                        k + ":" + ref,
                        cc,
                        "commission" if k == "commission" else "variable",
                        target,
                        q[k] * count,
                    )


def quote_values(t, s, n):
    # A valid reservation freezes its contract even when receipts arrive later.
    return quote(dict(t, expires="9999-12-31T00:00:00+00:00"), s["buy"], s["sell"], n)


def pending(c, ref, user, source, cc, amount, payer):
    need(
        source in SOURCES and cc in CC and payer and len(payer) <= 80,
        "Invalid payment.",
    )
    x = dict(
        source=source,
        currency=cc,
        amount=str(number(amount)),
        payer=payer,
        merchant="JAMPA-LAB-" + source,
        tenant=c.info.user,
        reference=ref,
    )
    old = get(c, "pending", ref)
    if old:
        need(old["data"] == x, "Payment reference conflict.")
        return old
    return event(c, "pending", ref, user, **x)


def payment_state(c, ref):
    return first(
        c,
        "select kind from finance_events where ref=%s and kind in ('pending','confirmed','expired','failed','disputed','resolved','reversed') order by seq desc limit 1",
        ref,
    )["kind"]


def signature(x, key):
    return hmac.digest(key, json.dumps(x, sort_keys=True).encode(), "sha256").hex()


def simulate(row, result, key):
    x = row["data"]
    # One deterministic provider reference per simulated request.
    prefix = {"MTN MoMo": "MOMO", "Orange Money": "OM", "Bank": "BANK"}[x["source"]]
    evidence = dict(
        x, result=result, transaction=prefix + "-" + x["tenant"] + "-" + x["reference"]
    )
    return evidence, signature(evidence, key)


def verify(c, row, evidence, sig, key, user):
    ref = row["ref"]
    expected, _ = simulate(row, evidence.get("result"), key)
    need(
        hmac.compare_digest(signature(evidence, key), sig)
        and evidence == expected
        and row["tenant"] == c.info.user,
        "Unverified payment.",
    )
    result = evidence["result"]
    need(result in ("confirmed", "failed"), "Bad provider response.")
    if get(c, result, ref):
        return
    need(
        payment_state(c, ref) == "pending"
        and now() - row["posted"] < timedelta(minutes=30),
        "Payment no longer pending.",
    )
    event(c, result, ref, user, **evidence)
    if result == "confirmed":
        post(
            c,
            "paid:" + ref,
            evidence["currency"],
            evidence["source"],
            "wallet",
            D(evidence["amount"]),
            user,
        )


def dispute(c, ref, user, reason):
    need(payment_state(c, ref) == "confirmed", "Cannot dispute this payment.")
    p = get(c, "confirmed", ref)["data"]
    event(c, "disputed", ref, user, reason=reason)
    post(c, "dispute:" + ref, p["currency"], "wallet", "disputed", D(p["amount"]), user)


def exchange(c, ref, user, cc, amount, version):
    t = terms(c)
    valid(t)
    need(cc in CC and version == t["version"], "Refresh the quoted exchange rate.")
    amount = number(amount)
    if get(c, "exchange", ref):
        old = get(c, "exchange", ref)["data"]
        need(cc == old["source"] and amount == D(old["amount"]), "Exchange conflict.")
        return
    need(book(c, cc)["wallet"] >= amount, "Cannot convert borrowed funds.")
    target = "LRD" if cc == "USD" else "USD"
    raw = amount * D(t["rate"]) if cc == "USD" else amount / D(t["rate"])
    value = raw.quantize(D(".01"), rounding=ROUND_DOWN)
    need(value > 0, "Amount too small.")
    post(c, "fx-out:" + ref, cc, "wallet", "exchange", amount, user)
    post(c, "fx-in:" + ref, target, "exchange", "wallet", value, user)
    event(
        c,
        "exchange",
        ref,
        user,
        source=cc,
        target=target,
        amount=amount,
        value=value,
        residual=raw - value,
        rate=t["rate"],
        version=version,
    )


def check_terms(x):
    need(
        x["mode"] in ("prepaid", "postpaid")
        and x["currency"] in CC
        and x["buyer"] in EVENTS
        and x["supplier"] in EVENTS,
        "Unsupported contract.",
    )
    for k in (
        "rate",
        "fee",
        "markup",
        "commission",
        "floor",
        "tax",
        "limit",
        "cap",
        "quota",
    ):
        number(
            x[k],
            0 if k == "quota" else 2 if k in ("cap", "limit") else 8,
            k not in ("rate", "quota", "cap"),
        )
    need(
        (x["mode"] == "postpaid") == bool(D(x["limit"]))
        and D(x["floor"]) >= D(".2")
        and all(D(x[k]) <= 1 for k in ("tax", "commission", "floor"))
        and D(x["markup"]) <= 10
        and D(x["rate"]) <= 10000,
        "Invalid floor, credit or percentage.",
    )
    need(x["agreement"] and x["partner"] and x["fx_source"], "Missing evidence.")


def propose(c, ref, user, op, x, reason):
    need(
        reason
        and op
        in (
            "terms",
            "refund",
            "resolve",
            "service",
            "credit",
            "debit",
            "close",
            "reopen",
            "settle",
            "clear",
        ),
        "Unknown adjustment.",
    )
    old = get(c, "request", ref)
    if old:
        need(
            old["actor"] == user
            and old["data"]["fields"] == x
            and old["data"]["reason"] == reason
            and old["data"]["operation"] == op,
            "Request conflict.",
        )
        return
    if op == "terms":
        check_terms(x)
    if op in ("credit", "debit", "service", "settle"):
        number(x["amount"])
        need(x["currency"] in CC, "Invalid currency.")
    if op == "service":
        need(
            x["label"] in ("Setup", "Monthly service", "Consulting"),
            "Only service fees allowed.",
        )
    if op in ("refund", "resolve"):
        need(get(c, "confirmed", x["link"]), "Unknown payment.")
    if op in ("credit", "debit"):
        need(get(c, "invoice", x["link"]), "Unknown invoice.")
    if op in ("service", "credit", "debit"):
        need(not get(c, "invoice", ref), "Invoice reference conflict.")
    event(
        c,
        "request",
        ref,
        user,
        operation=op,
        fields=x,
        reason=reason,
        version=terms(c)["version"],
    )


def decide(c, ref, user, decision):
    req = get(c, "request", ref)
    need(
        req
        and req["actor"] != user
        and not get(c, "decision", ref)
        and decision in ("approve", "reject"),
        "Independent review required.",
    )
    event(c, "decision", ref, user, decision=decision)
    if decision == "reject":
        return
    data = req["data"]
    x = data["fields"]
    op = data["operation"]
    link = x.get("link", "")
    t = terms(c)
    if op in ("terms", "service", "settle"):
        need(t["version"] == data["version"], "Terms changed. Reject and resubmit.")
    if op == "terms":
        for cc in CC:
            b = book(c, cc)
            need(b["wallet"] >= -limit(x, cc), "Limit below exposure.")
            need(not b["reserved"] and not b["disputed"], "Unsettled balances exist.")
            need(
                not b["partner"] or x["partner"] == t["partner"],
                "Settle previous reseller first.",
            )
        event(c, "terms", ref, user, **x, expires=now() + timedelta(days=30))
    elif op in ("refund", "resolve"):
        p = get(c, "confirmed", link)["data"]
        state = payment_state(c, link)
        need(state in ("confirmed", "resolved", "disputed"), "Already reversed.")
        cc = p["currency"]
        amount = D(p["amount"])
        dest = p["source"]
        if op == "resolve":
            need(state == "disputed", "No dispute.")
            dest = "wallet"
        elif state != "disputed":
            need(book(c, cc)["wallet"] >= amount, "Insufficient refundable funds.")
        post(
            c,
            op + ":" + link,
            cc,
            "disputed" if state == "disputed" else "wallet",
            dest,
            amount,
            user,
        )
        event(
            c,
            "resolved" if op == "resolve" else "reversed",
            link,
            user,
            request=ref,
            original=p["transaction"],
            source=p["source"],
        )
    elif op in ("credit", "debit", "service"):
        cc = x["currency"]
        v = number(x["amount"])
        if op == "service":
            valid(t)
            tax = rounded(v * D(t["tax"]))
            invoice(c, ref, user, cc, x["label"], v, tax, contract=t["version"])
        else:
            original = get(c, "invoice", link)["data"]
            need(
                original["currency"] == cc and not original["link"],
                "Select original invoice in same currency.",
            )
            if op == "credit":
                prior = sum(
                    -D(r["data"]["net"])
                    for r in feed(c, "invoice")
                    if r["data"]["link"] == link and D(r["data"]["net"]) < 0
                )
                need(v + prior <= D(original["net"]), "Credit exceeds original.")
                v = -v
            # Compute cumulative credit tax so split notes cannot refund excess tax.
            if v < 0:
                tax = rounded(
                    prior * D(original["tax"]) / D(original["net"])
                ) - rounded((prior - v) * D(original["tax"]) / D(original["net"]))
            else:
                tax = rounded(v * D(original["tax"]) / D(original["net"]))
            invoice(
                c,
                ref,
                user,
                cc,
                op.title() + " note",
                v,
                tax,
                link=link,
                account="adjustment",
                reason=data["reason"],
            )
        need(book(c, cc)["wallet"] >= -limit(t, cc), "Insufficient balance for fee.")
    elif op == "settle":
        cc = x["currency"]
        v = number(x["amount"])
        need(v <= book(c, cc)["partner"], "Exceeds payable.")
        post(c, "partner:" + ref, cc, "partner", "simulated payout", v, user)
        event(c, "payout", ref, user, partner=t["partner"], amount=v, currency=cc)
    elif op == "clear":
        need(
            get(c, "variance", link) and not get(c, "cleared", link),
            "No open variance.",
        )
        event(c, "cleared", link, user, evidence=data["reason"], request=ref)
    else:
        need(
            re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", link)
            and link < now().strftime("%Y-%m"),
            "Choose a completed month.",
        )
        closed = closed_month(c, link)
        need((op == "close") != closed, "Period state changed.")
        if op == "close":
            reconcile(c)
            need(
                not outstanding(c)
                and all(
                    not book(c, z)["reserved"] and not book(c, z)["disputed"]
                    for z in CC
                ),
                "Open exceptions or holds.",
            )
        balances = c.execute(
            """select currency,debit,credit,sum(amount) value from journal where to_char(posted at time zone 'UTC','YYYY-MM')=%s group by 1,2,3 order by 1,2,3""",
            (link,),
        ).fetchall()
        event(c, op, ref, user, month=link, totals=balances)


def closed_month(c, month):
    last = first(
        c,
        "select kind from finance_events where kind in ('close','reopen') and data->>'month'=%s order by seq desc limit 1",
        month,
    )
    return bool(last and last["kind"] == "close")


FIELDS = "reference route timestamp segments price currency tax".split()


def supplier(c):
    return [
        dict(
            reference=r["carrier_id"] or str(r["job"]),
            route=r["route"],
            timestamp=r["started"].astimezone(timezone.utc).isoformat(),
            segments=str(r["n"]),
            price=r["buy"],
            currency="USD",
            tax="0",
        )
        for r in c.execute(
            """select distinct on(a.job) a.job,a.carrier_id,m.route,a.started,e.data->>'units' n,m.snapshot->>'buy' buy from attempts a join messages m on a.job=m.id join finance_events e on e.ref=m.id::text and e.kind='carrier' where (e.data->>'units')::int>0 order by a.job,a.ordinal desc"""
        )
    ]


def variance(c, ref, issue, **evidence):
    key = hashlib.sha256((ref + issue).encode()).hexdigest()[:24]
    if not get(c, "variance", key):
        event(
            c,
            "variance",
            key,
            "reconcile",
            issue=issue,
            reference=ref,
            owner="admin",
            due=now() + timedelta(days=2),
            **evidence,
        )


def outstanding(c):
    return c.execute(
        "select * from finance_events v where kind='variance' and not exists(select from finance_events e where e.kind='cleared' and e.ref=v.ref) order by seq desc"
    ).fetchall()


def ingest(c, raw, user):
    need(0 < len(raw) <= 1000000, "Limit supplier CSV to 1 MB.")
    key = hashlib.sha256(raw).hexdigest()
    if get(c, "import", key):
        return
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        need(reader.fieldnames == FIELDS, "Use the expected supplier CSV columns.")
        rows = list(reader)
    except (UnicodeError, csv.Error):
        raise Denied("Invalid CSV.") from None
    need(0 < len(rows) <= 5000, "Expected 1 to 5000 rows.")
    expected = {x["reference"]: x for x in supplier(c)}
    for i, x in enumerate(rows):
        need(
            None not in x
            and all(v and len(v) <= 128 and "\x00" not in v for v in x.values()),
            "Malformed supplier row.",
        )
        ref = x["reference"]
        match = expected.get(ref)
        problem = None
        if get(c, "matched", ref):
            problem = "duplicate"
        elif not match:
            problem = "unmatched"
        else:
            try:
                timestamp = datetime.fromisoformat(x["timestamp"])
                need(timestamp.tzinfo, "Missing timezone.")
                if (
                    any(x[k] != match[k] for k in ("route", "currency", "segments"))
                    or timestamp != datetime.fromisoformat(match["timestamp"])
                    or any(
                        number(x[k], 8, True) != D(match[k]) for k in ("price", "tax")
                    )
                ):
                    problem = "mismatch"
                elif now() - timestamp > timedelta(days=2):
                    problem = "late"
            except ValueError:
                problem = "mismatch"
        if problem:
            variance(c, key + "-" + str(i), problem, row=x, expected=match)
        if not problem or problem == "late":
            event(c, "matched", ref, user, row=x, file=key)
    event(c, "import", key, user, count=len(rows))
    reconcile(c)


def reconcile(c):
    # Independently match each payment and every invoice to journal legs.
    for r in c.execute("""with expected as (
        select ref,kind,'paid:'||ref k,data->>'currency' cc,(data->>'amount')::numeric v from finance_events where kind='confirmed'
        union all select ref,kind,'refund:'||ref,data->>'currency',(data->>'amount')::numeric from finance_events f where kind='confirmed' and exists(select from finance_events x where x.ref=f.ref and x.kind='reversed')
        union all select ref,kind,(case when data ? 'basis' then 'sales:' when data->>'link'<>'' then 'adjustment:' else 'service:' end)||ref,data->>'currency',abs((data->>'net')::numeric) from finance_events where kind='invoice'
        union all select ref,kind,'tax:'||ref,data->>'currency',abs((data->>'tax')::numeric) from finance_events where kind='invoice' and (data->>'tax')::numeric<>0)
        select e.* from expected e left join journal j on j.ref=e.k where j.amount is distinct from e.v or j.currency is distinct from e.cc"""):
        variance(c, r["k"], "journal mismatch", expected=r)
    for r in supplier(c):
        if not get(c, "matched", r["reference"]):
            variance(c, r["reference"], "missing", expected=r)
    for x in c.execute(
        """select ref,posted from finance_events f where kind='quote' and posted<now()-interval '1 day' and not exists(select from finance_events s where s.kind='settled' and s.ref=f.ref)"""
    ):
        variance(c, x["ref"], "aged reservation")
    for cc in CC:
        b = book(c, cc)
        need(b.get("clearing", 0) == 0, "Unbalanced clearing account.")
        for a in ("reserved", "disputed"):
            need(b[a] >= 0, "Negative hold.")


def maintenance(c):
    for x in c.execute(
        """select ref from finance_events p where kind='pending' and posted<=now()-interval '30 minutes' and not exists(select from finance_events e where e.ref=p.ref and e.kind in ('confirmed','expired','failed'))"""
    ):
        event(c, "expired", x["ref"], "scheduler")
    day = now().date()
    if not get(c, "daily", day):
        reconcile(c)
        for invoice_row in documents(c):
            if invoice_row["status"] == "overdue" and not get(
                c, "overdue", invoice_row["ref"]
            ):
                event(
                    c,
                    "overdue",
                    invoice_row["ref"],
                    "scheduler",
                    amount=invoice_row["outstanding"],
                    currency=invoice_row["data"]["currency"],
                )
        event(c, "daily", day, "scheduler", exceptions=len(outstanding(c)))
