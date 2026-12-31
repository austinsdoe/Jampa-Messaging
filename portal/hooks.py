"""Offline partner transport, signing, durable receiver and retry handling."""

import hashlib, hmac, json, secrets, time, uuid
from datetime import timedelta
from psycopg.types.json import Jsonb
from core.engine import first, need, Denied
from . import transport as https
from http.client import HTTPException
from .store import now, vault

URL = "https://receiver.jampa.test/events"
DELAYS = (60, 300, 1800, 7200, 43200)


def pack(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def sign(key, stamp, raw):
    return hmac.new(key, str(stamp).encode() + b"." + raw, hashlib.sha256).hexdigest()


def emit(c, job, status):
    c.execute(
        """insert into deliveries(subscription,job,status,correlation)
    select s.id,j.job,%s,j.correlation from subscriptions s join api_jobs j on j.family=s.family
    where j.job=%s and s.active and not s.removed""",
        (status, job),
    )


def payload(d):
    return dict(
        version=1,
        id=str(d["id"]),
        type="message.status",
        sequence=d["seq"],
        occurred=d["created"].isoformat(),
        resource=str(d["job"]),
        status=d["status"],
        reference=d["correlation"],
    )


def receive(c, sub, kid, stamp, raw, signature):
    need(
        str(sub["kid"]) == kid
        and sub["active"]
        and not sub["removed"]
        and abs(time.time() - stamp) <= 300,
        "invalid_signature",
    )
    key = vault().decrypt(bytes(sub["secret"]))
    need(hmac.compare_digest(sign(key, stamp, raw), signature), "invalid_signature")
    body = json.loads(raw)
    d = first(
        c,
        "select * from deliveries where id::text=%s and subscription=%s",
        body.get("id"),
        sub["id"],
    )
    need(d and raw == pack(payload(d)), "invalid_event")
    c.execute(
        "insert into inbound(id,subscription,body) values(%s,%s,%s) on conflict do nothing",
        (d["id"], sub["id"], Jsonb(body)),
    )
    return 204, 0


def local(c, sub, *args):
    # No DNS resolution, redirects, sockets or network fallback in the sandbox.
    need(sub["url"] == URL, "invalid_endpoint")
    return receive(c, sub, *args)


def partner(c, sub, kid, stamp, raw, sig):
    if sub["url"] == URL:
        return local(c, sub, kid, stamp, raw, sig)
    try:
        status, after, _ = https.send(
            c.info.user,
            sub["url"],
            raw,
            {
                "X-Jampa-Timestamp": str(stamp),
                "X-Jampa-Key-ID": kid,
                "X-Jampa-Signature": sig,
            },
        )
        return status, after
    except Denied:
        return 403, 0
    except HTTPException:
        return 0, 0


def deliver(c, transport=partner):
    for d in c.execute("""select d.* from deliveries d join subscriptions s on s.id=d.subscription
      where d.state='pending' and d.due<=clock_timestamp() and s.active and not s.removed
      order by d.seq limit 50 for update of d""").fetchall():
        sub = first(
            c, "select * from subscriptions where id=%s and active", d["subscription"]
        )
        if not sub:
            continue
        raw = pack(payload(d))
        stamp = int(time.time())
        kid = str(sub["kid"])
        sig = sign(vault().decrypt(bytes(sub["secret"])), stamp, raw)
        try:
            status, after = transport(c, sub, kid, stamp, raw, sig)
        except OSError:
            status, after = 0, 0
        tries = d["tries"]
        ack = 200 <= status < 300
        retry = status in (0, 408, 429) or 500 <= status <= 599
        state = "ack" if ack else "pending" if retry and tries < len(DELAYS) else "dead"
        delay = (
            max(after, DELAYS[tries] + secrets.randbelow(11))
            if state == "pending"
            else 0
        )
        log = dict(status=status, time=stamp, kid=kid, delay=delay)
        c.execute(
            "update deliveries set state=%s,tries=tries+1,due=%s,history=history||%s where id=%s",
            (state, now() + timedelta(seconds=delay), Jsonb([log]), d["id"]),
        )
        if state != "pending":
            errors = 0 if ack else sub["failures"] + 1
            c.execute(
                "update subscriptions set failures=%s,active=%s where id=%s",
                (errors, errors < 3, sub["id"]),
            )


def subscribe(c, family, url):
    if url != URL:
        challenge = secrets.token_urlsafe(32)
        try:
            status, _, echo = https.send(
                c.info.user, url, pack({"challenge": challenge}), {}
            )
        except (HTTPException, OSError):
            raise Denied("invalid_endpoint") from None
        need(200 <= status < 300 and echo == challenge, "invalid_endpoint")
    need(
        first(c, "select count(*) n from subscriptions where not removed")["n"] < 10,
        "subscription_limit",
    )
    secret = secrets.token_urlsafe(32)
    encrypted = vault().encrypt(secret.encode())
    return first(
        c,
        "insert into subscriptions(family,url,kid,secret) values(%s,%s,%s,%s) returning id,kid,url,active",
        family,
        url,
        uuid.uuid4(),
        encrypted,
    )
