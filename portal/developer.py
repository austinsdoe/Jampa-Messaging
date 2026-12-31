"""Versioned loopback API. Every request runs under a tenant-specific DB login."""

import hmac, ipaddress, json, re, secrets, time, uuid
from decimal import Decimal
from threading import Lock
from flask import (
    Blueprint,
    request,
    jsonify,
    g,
    render_template,
    redirect,
    abort,
    flash,
)
from psycopg.types.json import Jsonb
from cryptography.fernet import InvalidToken
from .store import ORGS, ROOT, Bound, vault, digest
from . import money, hooks, risk
from core.engine import lab, first, need, Denied, plan

bp = Blueprint("developer", __name__, url_prefix="/v1")
SCOPES = (
    "messages:write",
    "messages:read",
    "usage:read",
    "billing:read",
    "otp:write",
    "hooks:manage",
)
SAFE = set(SCOPES) - {"billing:read"}
CAPS = dict(tenant=60, device=6, network=30, country=40, usd=Decimal("3"))
INBOX = {}
mutex = Lock()


def audit(c, actor, op, resource=""):
    c.execute(
        "insert into api_log(actor,action,resource) values(%s,%s,%s)",
        (str(actor), op, str(resource)),
    )


def issue(c, label, scopes, network, family=None):
    need(
        0 < len(label) <= 48 and set(scopes) <= set(SCOPES) and scopes,
        "Invalid label or scope.",
    )
    try:
        net = ipaddress.ip_network(network, strict=True)
    except ValueError:
        raise Denied("Invalid IP network.") from None
    need(net.is_loopback, "Use a loopback network.")
    secret = "jmp_test_" + c.info.user + "_" + secrets.token_urlsafe(32)
    row = first(
        c,
        "insert into api_keys(family,label,hash,hint,scopes,network) values(%s,%s,%s,%s,%s,%s) returning id,family",
        family or uuid.uuid4(),
        label,
        digest(secret),
        secret[-6:],
        list(scopes),
        net,
    )
    return secret, row


def console(c, data, secret=None):
    keys = c.execute(
        "select id,label,hint,scopes,network,active from api_keys order by created desc"
    ).fetchall()
    return render_template(
        "developer.html",
        **data,
        keys=keys,
        scopes=SCOPES if g.role == "owner" else sorted(SAFE),
        secret=secret,
        subscriptions=c.execute(
            "select id,url,kid,active from subscriptions where not removed"
        ).fetchall(),
        deliveries=c.execute(
            "select id,status,state,history,seq from deliveries order by seq desc limit 100"
        ).fetchall(),
        logs=c.execute("select * from api_log order by seq desc limit 40").fetchall(),
    )


def manage(c, op):
    ref = request.form.get("id", "")
    secret = None
    if op == "issue":
        scopes = request.form.getlist("scope")
        if g.role != "owner" and not set(scopes) <= SAFE:
            abort(403)
        secret, key = issue(
            c,
            request.form.get("label", "").strip(),
            scopes,
            request.form.get("network", ""),
        )
        ref = key["id"]
    elif op in ("rotate", "revoke"):
        row = first(c, "select * from api_keys where id::text=%s and active", ref)
        need(row, "Unknown key.")
        if g.role != "owner" and not set(row["scopes"]) <= SAFE:
            abort(403)
        c.execute("update api_keys set active=false where id=%s", (row["id"],))
        if op == "rotate":
            secret, _ = issue(
                c, row["label"], row["scopes"], str(row["network"]), row["family"]
            )
        else:
            c.execute(
                "update subscriptions set active=false,removed=true where family=%s",
                (row["family"],),
            )
    elif op in ("rotate_hook", "enable"):
        row = first(
            c, "select * from subscriptions where id::text=%s and not removed", ref
        )
        need(row, "Unknown subscription.")
        if op == "rotate_hook":
            secret = secrets.token_urlsafe(32)
            c.execute(
                "update subscriptions set kid=gen_random_uuid(),secret=%s where id=%s",
                (vault().encrypt(secret.encode()), row["id"]),
            )
        else:
            c.execute(
                "update subscriptions set active=true,failures=0 where id=%s",
                (row["id"],),
            )
    elif op == "replay":
        need(
            first(
                c,
                "update deliveries d set tries=0,state='pending',due=now() from subscriptions s where d.subscription=s.id and s.active and d.state='dead' and d.id::text=%s returning d.id",
                ref,
            ),
            "Only failed events on active subscriptions can be replayed.",
        )
    elif op == "inbox":
        with mutex:
            entry = INBOX.pop((g.org, ref), None)
        need(entry and entry[0] > time.time(), "No unused local preview.")
        secret = entry[1]
    else:
        abort(403)
    audit(c, g.user, op, ref)
    if secret:
        return console(c, dict(page="integrations", title="Developer sandbox"), secret)
    flash("Sandbox updated.")
    return redirect("/integrations")


class Fault(Exception):
    def __init__(self, code, status=400):
        self.code, self.status = code, status


def check(ok, code="invalid_request", status=400):
    if not ok:
        raise Fault(code, status)


def mac(v):
    return hmac.digest((ROOT / "api.key").read_bytes(), v.encode(), "sha256").hex()


def clean(obj):
    return json.loads(json.dumps(obj, default=str))


def fields(x, *names):
    check(
        isinstance(x, dict)
        and set(x) == set(names)
        and all(
            isinstance(v, str)
            and 0 < len(v) <= 500
            and v.strip() == v
            and "\x00" not in v
            for v in x.values()
        )
    )


def identifier(v):
    check(re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", v))
    return v


def price(core, c, x, template="notice"):
    fields(x, "to", "sender", "purpose", "template", "text", "reference")
    identifier(x["reference"])
    check(
        (x["sender"], x["purpose"], x["template"]) == ("JAMPA", "service", template)
        and not re.search(r"https?://|www\.|[{}]", x["text"], re.I),
        "invalid_template",
    )
    check(re.fullmatch(r"\+[1-9][0-9]{6,14}", x["to"]))
    encoding, parts = plan(x["text"])
    t, r, _, cost = core.choose(
        c, x["to"], "JAMPA", "service", template, len(parts), "sim", Decimal("100")
    )
    q = money.quote(money.terms(c), r["buy"], r["sell"], len(parts))
    return clean(
        dict(
            currency=q["currency"],
            total=q["total"],
            tax=q["tax"],
            version=q["version"],
            parts=len(parts),
            encoding=encoding,
            route=r["code"],
            base=cost,
            policy=digest(json.dumps(r, sort_keys=True)),
            revision=t["revision"],
        )
    )


def enqueue(c, core, family, x, max_cost):
    job = Bound(core, c).submit(
        "api-" + uuid.uuid4().hex,
        x["to"],
        x["text"],
        template=x["template"],
        max_cost=str(max_cost),
    )
    money.flush(c)
    c.execute(
        "insert into api_jobs(job,family,correlation) values(%s,%s,%s)",
        (job, family, x["reference"]),
    )
    hooks.emit(c, job, "queued")
    return job


def run_job(c, core, job):
    bound = Bound(core, c)
    lease = first(
        c,
        "update outbox set owner=gen_random_uuid(),generation=generation+1,lease_until=now()+interval '1 minute' where job=%s and owner is null returning job,owner,generation",
        job,
    )
    if not lease:
        return False
    c.execute("update messages set state='leased' where id=%s", (job,))
    a = bound.begin(lease)
    if not a:
        state = first(c, "select state from messages where id=%s", job)["state"]
        if state != "queued":
            hooks.emit(c, job, state)
        return False
    need(a["adapter"] == "sim", "sim_only")
    m = first(c, "select parts,snapshot from messages where id=%s", job)
    ref = uuid.uuid4().hex
    bound.finish(a["attempt"], "accepted", ref)
    hooks.emit(c, job, "accepted")
    for i in range(1, m["parts"] + 1):
        bound.receipt(m["snapshot"]["account"], ref + str(i), ref, i, "delivered")
    money.flush(c)
    hooks.emit(c, job, "delivered")
    return True


def tick(c, core):
    for row in c.execute(
        "select j.job from api_jobs j join outbox o on o.job=j.job where o.owner is null and o.due<=now() order by j.seq limit 30"
    ).fetchall():
        run_job(c, core, row["job"])
    hooks.deliver(c)
    with mutex:
        for k in [k for k, v in INBOX.items() if v[0] <= time.time()]:
            INBOX.pop(k, None)


def challenge(c, core, f, x):
    fields(x, "to", "purpose", "device", "session")
    check(
        x["purpose"] in ("login", "order")
        and re.fullmatch(r"\+[1-9][0-9]{6,14}", x["to"])
    )
    dest = mac(x["to"])
    network = mac(request.remote_addr)
    device = mac(x["device"])
    country = "LR" if x["to"].startswith("+231") else "US"
    counts = first(
        c,
        """select count(*) tenant,count(*) filter(where device=%s) device,count(*) filter(where network=%s) network,
    count(*) filter(where country=%s) country,count(*) filter(where destination=%s) n,
    bool_or(destination=%s and created>clock_timestamp()-interval '60 seconds') recent,coalesce(sum(usd),0) spent
    from challenges where created>clock_timestamp()-interval '10 minutes'""",
        device,
        network,
        country,
        dest,
        dest,
    )
    check(
        not counts["recent"]
        and counts["n"] < 3
        and all(
            counts[k] < CAPS[k] for k in ("tenant", "device", "network", "country")
        ),
        "otp_limit",
        429,
    )
    challenge_id = uuid.uuid4().hex
    # Persist only an inert, fixed-width rendering for route selection and billing.
    msg = dict(
        to=x["to"],
        sender="JAMPA",
        purpose="service",
        template="verification",
        text="Jampa verification code: ******",
        reference=challenge_id,
    )
    q = price(core, c, msg, "verification")
    usd = Decimal(q["total"]) / (
        Decimal(money.terms(c)["rate"]) if q["currency"] == "LRD" else 1
    )
    check(counts["spent"] + usd <= CAPS["usd"], "otp_limit", 429)
    job = enqueue(c, core, f, msg, q["base"])
    code = f"{secrets.randbelow(1000000):06d}"
    check(run_job(c, core, job), "temporarily_unavailable", 503)
    c.execute(
        "update challenges set consumed=true where destination=%s and purpose=%s and family=%s",
        (dest, x["purpose"], f),
    )
    c.execute(
        """insert into challenges(id,family,destination,purpose,device,network,country,session_hash,verifier,job,usd)
    values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            challenge_id,
            f,
            dest,
            x["purpose"],
            device,
            network,
            country,
            mac(x["session"]),
            mac(challenge_id + code),
            job,
            usd,
        ),
    )
    g.preview = (challenge_id, code, dest, x["purpose"], str(f))
    return 202, dict(id=challenge_id, status="pending", expires_in=300)


def verify(c, f, ref, x):
    fields(x, "code", "session", "purpose", "to")
    check(re.fullmatch(r"[0-9]{6}", x["code"]))
    row = first(
        c,
        "select * from challenges where replace(id::text,'-','')=%s and family=%s and not consumed and attempts<5 and expires>clock_timestamp() for update",
        ref,
        f,
    )
    ok = bool(
        row
        and row["purpose"] == x["purpose"]
        and row["destination"] == mac(x["to"])
        and row["session_hash"] == mac(x["session"])
        and hmac.compare_digest(row["verifier"], mac(ref + x["code"]))
    )
    if row:
        c.execute(
            "update challenges set consumed=%s,attempts=attempts+1 where id=%s",
            (ok, row["id"]),
        )
        if not ok and row["attempts"] >= 4:
            risk.signal(c, "Verification failures")
        if ok or row["attempts"] >= 4:
            g.drop = ref
    return 200, dict(verified=ok)


def page(c, f):
    try:
        n = int(request.args.get("limit", "50"))
        cursor = request.args.get("cursor")
        start = 0
        if cursor:
            subject, last = vault().decrypt(cursor.encode()).decode().split(":")
            check(subject == str(f))
            start = int(last)
    except (InvalidToken, ValueError):
        raise Fault("invalid_cursor") from None
    check(1 <= n <= 200)
    rows = c.execute(
        """select j.seq,j.job id,j.correlation reference,m.state status,m.parts,m.created,
    q.data->>'currency' currency,q.data->>'total' maximum,coalesce(i.data->>'total','0') charged
    from api_jobs j join messages m on j.job=m.id join finance_events q on q.kind='quote' and q.ref=m.id::text
    left join finance_events i on i.kind='invoice' and i.ref=m.id::text
    where j.family=%s and j.seq>%s order by j.seq limit %s""",
        (f, start, n + 1),
    ).fetchall()
    cursor = (
        vault().encrypt(f"{f}:{rows[n - 1]['seq']}".encode()).decode()
        if len(rows) > n
        else None
    )
    return dict(items=rows[:n], next_cursor=cursor)


def dispatch(c, core, f, op, x, ref):
    if op == "quotes":
        q = price(core, c, x)
        r = first(
            c,
            "insert into api_quotes(family,payload,pricing) values(%s,%s,%s) returning id,expires",
            f,
            core.box.encrypt(hooks.pack(x)),
            Jsonb(q),
        )
        return 201, dict(
            r, **{k: q[k] for k in ("currency", "total", "tax", "parts", "encoding")}
        )
    if op in ("messages", "bulk"):
        ids = (
            [x["quote_id"]]
            if op == "messages" and set(x) == {"quote_id"}
            else x.get("quote_ids")
            if op == "bulk" and set(x) == {"quote_ids"}
            else None
        )
        check(
            isinstance(ids, list)
            and 1 <= len(ids) <= 100
            and all(isinstance(k, str) for k in ids)
            and len(set(ids)) == len(ids)
        )
        jobs = []
        for qid in ids:
            r = first(
                c,
                "select *,expires>clock_timestamp() and not used valid from api_quotes where id::text=%s and family=%s",
                qid,
                f,
            )
            check(r, "not_found", 404)
            check(r["valid"], "stale_quote", 409)
            msg = json.loads(core.box.decrypt(bytes(r["payload"])))
            check(price(core, c, msg) == r["pricing"], "stale_quote", 409)
            job = enqueue(c, core, f, msg, r["pricing"]["base"])
            c.execute("update api_quotes set used=true where id=%s", (r["id"],))
            jobs.append(
                dict(id=job, status="queued", location="/v1/messages/" + str(job))
            )
        return 202, jobs[0] if op == "messages" else dict(items=jobs)
    if op == "lookup":
        row = first(
            c,
            "select m.id,m.state status,m.parts,m.created,j.correlation reference from api_jobs j join messages m on m.id=j.job where m.id::text=%s and j.family=%s",
            ref,
            f,
        )
        check(row, "not_found", 404)
        return 200, row
    if op == "usage":
        return 200, page(c, f)
    if op == "balance":
        t = money.terms(c)
        out = {}
        for cc in money.CC:
            b = money.book(c, cc)
            out[cc] = dict(
                net=b["wallet"],
                available=b["wallet"] + money.limit(t, cc),
                reserved=b["reserved"],
                disputed=b["disputed"],
            )
        return 200, out
    if op == "verifications":
        return challenge(c, core, f, x)
    if op == "checks":
        return verify(c, f, ref, x)
    if op == "subscriptions":
        fields(x, "url")
        return 201, hooks.subscribe(c, f, x["url"])
    if op == "list_hooks":
        return 200, dict(
            items=c.execute(
                "select id,url,kid,active from subscriptions where family=%s and not removed order by id",
                (f,),
            ).fetchall()
        )
    if op == "unsubscribe":
        check(not x)
        row = first(
            c,
            "update subscriptions set active=false,removed=true where family=%s and id::text=%s and not removed returning id,active",
            f,
            ref,
        )
        check(row, "not_found", 404)
        return 200, row
    raise Fault("not_found", 404)


ROUTES = [
    ("quotes", "POST", "/quotes", "messages:write"),
    ("messages", "POST", "/messages", "messages:write"),
    ("bulk", "POST", "/messages/bulk", "messages:write"),
    ("lookup", "GET", "/messages/<ref>", "messages:read"),
    ("usage", "GET", "/usage", "usage:read"),
    ("balance", "GET", "/balance", "billing:read"),
    ("verifications", "POST", "/verifications", "otp:write"),
    ("checks", "POST", "/verifications/<ref>/checks", "otp:write"),
    ("subscriptions", "POST", "/subscriptions", "hooks:manage"),
    ("list_hooks", "GET", "/subscriptions", "hooks:manage"),
    ("unsubscribe", "DELETE", "/subscriptions/<ref>", "hooks:manage"),
]


def parse_pairs(pairs):
    check(len(dict(pairs)) == len(pairs))
    return dict(pairs)


def perform(c, core, key, op, ref):
    f = key["family"]
    if request.method in ("GET", "HEAD"):
        return dispatch(c, core, f, op, {}, ref)
    token = request.headers.get("Idempotency-Key", "")
    check(re.fullmatch(r"[A-Za-z0-9._-]{1,96}", token), "idempotency_required")
    check((request.content_length or 0) <= 32768, "body_too_large", 413)
    if request.method == "DELETE":
        check(not request.data)
        x = {}
    else:
        check(request.mimetype == "application/json", "json_required", 415)
        try:
            x = json.loads(request.data.decode(), object_pairs_hook=parse_pairs)
            check(type(x) is dict)
            json.dumps(x, ensure_ascii=False, allow_nan=False).encode()
        except (ValueError, RecursionError):
            raise Fault("invalid_request") from None
    path = op + ":" + ref
    fp = mac(hooks.pack(x).decode())
    old = first(
        c,
        "select * from api_retry where family=%s and op=%s and token=%s",
        f,
        path,
        digest(token),
    )
    if old:
        check(old["hash"] == fp, "idempotency_conflict", 409)
        return old["status"], old["result"]
    status, data = dispatch(c, core, f, op, x, ref)
    c.execute(
        "insert into api_retry(family,op,token,hash,status,result) values(%s,%s,%s,%s,%s,%s)",
        (f, path, digest(token), fp, status, Jsonb(clean(data))),
    )
    return status, data


def response(status, data):
    r = jsonify(clean(data))
    r.status_code = status
    r.headers["X-Request-ID"] = g.rid
    if "location" in data:
        r.headers["Location"] = data["location"]
    if status in (429, 503):
        r.headers["Retry-After"] = "600" if data.get("error") == "otp_limit" else "60"
    return r


def handle(op, scope, ref=""):
    g.rid = uuid.uuid4().hex
    auth = request.headers.get("Authorization", "")
    match = re.fullmatch("Bearer (jmp_test_([a-z]+)_[a-zA-Z0-9_-]{43})", auth)
    if not match or match[2] not in ORGS:
        return response(401, dict(error="invalid_key"))
    core = lab(match[2])
    with core.tx() as c:
        key = first(
            c, "select * from api_keys where hash=%s and active", digest(match[1])
        )
        if not key:
            return response(401, dict(error="invalid_key"))
        if ipaddress.ip_address(request.remote_addr or "0.0.0.0") not in key["network"]:
            risk.signal(c, "API network")
            return response(403, dict(error="ip_denied"))
        if scope not in key["scopes"]:
            risk.signal(c, "API scope")
            return response(403, dict(error="scope_denied"))
        n = first(
            c,
            "select count(*) n,count(*) filter(where actor=%s) k from api_log where action like 'call:%%' and stamp>clock_timestamp()-interval '1 minute'",
            str(key["family"]),
        )
        if n["n"] >= 240 or n["k"] >= 60:
            risk.signal(c, "API rate")
            return response(429, dict(error="rate_limit"))
        audit(c, key["family"], "call:" + op, g.rid)
        try:
            with c.transaction():
                status, data = perform(c, core, key, op, ref)
        except Fault as exc:
            status, data = exc.status, dict(error=exc.code)
            if exc.code == "otp_limit":
                risk.signal(c, "OTP limit")
            if status == 429:
                audit(c, key["family"], "abuse_review", g.rid)
        except Denied as exc:
            code = {
                "no_permission": "permission_denied",
                "suspended": "suspended",
                "no_eligible_route": "route_unavailable",
                "invalid_endpoint": "invalid_endpoint",
                "Insufficient available funds or credit.": "insufficient_credit",
            }.get(str(exc), "policy_denied")
            status, data = (
                (402 if code == "insufficient_credit" else 422),
                dict(error=code),
            )
    if status < 300:
        with mutex:
            if hasattr(g, "preview"):
                ref, code, *binding = g.preview
                for k in [
                    k for k, v in INBOX.items() if v[2:] == binding and k[0] == match[2]
                ]:
                    INBOX.pop(k, None)
                INBOX[match[2], ref] = [time.time() + 300, code, *binding]
            if hasattr(g, "drop"):
                INBOX.pop((match[2], g.drop), None)
    return response(status, data)


for op, method, path, scope in ROUTES:
    bp.add_url_rule(
        path,
        op,
        lambda ref="", op=op, scope=scope: handle(op, scope, ref),
        methods=[method],
    )
