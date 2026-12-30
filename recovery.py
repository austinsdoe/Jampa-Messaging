"""Single-node lab recovery. The simulated peer owns the ticket outcomes."""

import hashlib
import re
import time

import guard

TERMINAL = {"DELIVRD", "UNDELIV", "EXPIRED", "REJECTD", "DELETED"}


def init():
    with guard.db() as c:
        c.executescript("""
        create table if not exists peer_pending(mid text,copy integer,src blob,dst blob,status text,due real,primary key(mid,copy));
        create table if not exists requests(uid text,k text,digest text,job text,primary key(uid,k));
        create index if not exists bystatus on attempts(status);
        create index if not exists byjob on tickets(job,n);
        create table if not exists repairs(job text,ticket integer primary key,decision text,stamp real);
        create table if not exists subscriptions(job text primary key,depth integer,method text);
        create table if not exists outbox(job text,level integer,status text,carrier text,
          tries integer default 0,due real default 0,state text default 'ready',primary key(job,level));
        create table if not exists consumed(job text,level integer,status text,primary key(job,level));
        create index if not exists linkjob on links(job);
        """)


def reserve(uid, key, args):
    if key is None:
        return None
    key = guard.norm(key)
    if not re.fullmatch("[A-Za-z0-9._-]{1,96}", key):
        return False
    digest = hashlib.sha256(
        repr(sorted((k, v) for k, v in args.items() if k != b"password")).encode()
    ).hexdigest()
    with guard.db() as c:
        if c.execute(
            "insert or ignore into requests values(?,?,?,NULL)", (uid, key, digest)
        ).rowcount:
            return None
        old, job = c.execute(
            "select digest,job from requests where uid=? and k=?", (uid, key)
        ).fetchone()
        return job if old == digest and job else False


def finish(uid, key, job):
    if key is not None:
        with guard.db() as c:
            c.execute(
                "update requests set job=? where uid=? and k=? and job is null",
                (job, uid, guard.norm(key)),
            )


def subscribe(job, level, method):
    method = guard.norm(method).upper()
    if method not in ("POST", "GET") or int(level) not in (1, 2, 3):
        raise ValueError("bad subscription")
    with guard.db() as c:
        c.execute("insert into subscriptions values(?,?,?)", (job, int(level), method))


def ticket(job, pdu):
    with guard.db() as c:
        n = c.execute("select max(n) from tickets where job=?", (job,)).fetchone()[0]
        if not n or n > 99999:
            raise RuntimeError("invalid lab ticket")
    # Synthetic single-part contract. Multipart outcomes cannot be inferred from one part.
    if hasattr(pdu, "nextPdu"):
        with guard.db() as c:
            c.execute("update tickets set outcome='multipart' where n=?", (n,))
    else:
        pdu.params["service_type"] = f"{n:05d}".encode()


def peer_record(token, dst, outcome, carrier, receipt=None):
    """Persist the simulator decision and any promised DLRs atomically."""
    if not token:
        return receipt is None
    if len(token) != 5 or not token.isdigit():
        return False
    with guard.db() as c:
        if not c.execute(
            "update tickets set outcome=?,carrier=? where n=? and dst=? and outcome is null and closed=0",
            (outcome, carrier, int(token), dst),
        ).rowcount:
            return False
        if receipt and outcome == "ESME_ROK":
            src, mode = receipt
            state = "UNDELIV" if mode == "undeliv" else "DELIVRD"
            due = time.time() + (2 if mode == "delay" else 0.3)
            for copy in range(2 if mode == "duplicate" else 1):
                c.execute(
                    "insert into peer_pending values(?,?,?,?,?,?)",
                    (carrier, copy, src, dst.encode(), state, due + 0.05 * copy),
                )
        return True


def pending():
    with guard.db() as c:
        return c.execute(
            "select mid,copy,src,dst,status from peer_pending where due<=? order by due limit 100",
            (time.time(),),
        ).fetchall()


def peer_ack(mid, copy):
    with guard.db() as c:
        c.execute("delete from peer_pending where mid=? and copy=?", (mid, copy))


def recover(startup=False):
    # Startup requires exclusive ownership after the old process has died.
    # Sealing and accepting compete for the same transaction. A delayed old
    # packet cannot be accepted after its ticket is sealed.
    with guard.db() as c:
        c.execute("begin immediate")
        rows = c.execute(
            """select a.id,a.status,t.n,t.outcome,t.carrier from attempts a
        left join tickets t on t.n=(select max(n) from tickets where job=a.id)
        where a.status='uncertain' or (a.status='inflight' and ?)""",
            (startup,),
        ).fetchall()
        for job, status, n, outcome, mid in rows:
            decision = "review"
            if n and outcome == "ESME_ROK" and mid:
                c.execute("insert or ignore into links values('trial',?,?)", (mid, job))
                decision = outcome
            elif outcome in ("ESME_RINVDSTADR", "ESME_RTHROTTLED"):
                decision = outcome
            elif n and outcome is None and startup and status == "inflight":
                decision = "retryable"
            if n:
                c.execute("update tickets set closed=1 where n=?", (n,))
                c.execute(
                    "insert or ignore into repairs values(?,?,?,?)",
                    (job, n, decision, time.time()),
                )
            c.execute("update attempts set status=? where id=?", (decision, job))


def enqueue(c, job, level, status, carrier):
    c.execute(
        "insert or ignore into outbox(job,level,status,carrier) values(?,?,?,?)",
        (job, level, status, carrier),
    )


def prepare():
    with guard.db() as c:
        c.execute("begin immediate")
        for (
            job,
            depth,
            status,
            mid,
        ) in c.execute("""select s.job,s.depth,a.status,l.carrier
            from subscriptions s join attempts a on s.job=a.id left join links l on l.job=s.job
            where a.status like 'ESME_%'""").fetchall():
            if depth in (1, 3):
                enqueue(c, job, 1, status, mid or "")
            if depth == 1 or not mid or status != "ESME_ROK":
                continue
            ids = c.execute(
                "select count(*) from links where (peer='trial' and carrier=?) or job=?",
                (mid, job),
            ).fetchone()[0]
            values = {
                r[0]
                for r in c.execute(
                    "select status from receipts where peer='trial' and carrier=?",
                    (mid,),
                )
            } & TERMINAL
            multipart = c.execute(
                "select 1 from tickets where job=? and outcome='multipart'", (job,)
            ).fetchone()
            if ids != 1 or len(values) > 1 or multipart:
                c.execute(
                    "insert or ignore into outbox(job,level,state) values(?,2,'review')",
                    (job,),
                )
                c.execute(
                    "update outbox set state='review' where job=? and level=2", (job,)
                )
            elif values:
                enqueue(c, job, 2, values.pop(), mid)


def consume(job, level, status):
    with guard.db() as c:
        c.execute("begin immediate")
        row = c.execute(
            "select status from consumed where job=? and level=?", (job, level)
        ).fetchone()
        if row and row[0] != status:
            raise ValueError("conflicting callback")
        return bool(
            c.execute(
                "insert or ignore into consumed values(?,?,?)", (job, level, status)
            ).rowcount
        )


def pump(post):
    prepare()
    with guard.db() as c:
        rows = c.execute(
            """select o.job,o.level,o.status,o.carrier,o.tries,s.method from outbox o
            join subscriptions s using(job) where state='ready' and due<=? and
            (level=1 or depth=2 or exists(select 1 from outbox x where x.job=o.job and x.level=1 and x.state='acked'))
            limit 50""",
            (time.time(),),
        ).fetchall()
    for job, level, status, carrier, tries, method in rows:
        ok = post(
            method,
            {
                "id": job,
                "level": level,
                "message_status": status,
                "id_smsc": carrier,
                "err": "000" if status in ("ESME_ROK", "DELIVRD") else "001",
            },
        )
        state = "acked" if ok else ("review" if tries >= 7 else "ready")
        with guard.db() as c:
            c.execute(
                """update outbox set state=?,tries=tries+1,due=? where job=? and level=? and state='ready'""",
                (state, time.time() + min(30, 0.25 * 2**tries), job, level),
            )


def run():
    import requests

    s = requests.Session()
    s.trust_env = False

    def post(method, fields):
        try:
            r = s.request(
                method,
                "http://127.0.0.1:9080/dlr",
                allow_redirects=False,
                timeout=2,
                **{"params" if method == "GET" else "data": fields},
            )
            return r.status_code == 200 and r.content == b"ACK/Jasmin"
        except requests.RequestException:
            return False

    while True:
        recover()
        pump(post)
        time.sleep(0.12)


def http_receipt(peer, carrier):
    """Skip cache lookup only when the durable HTTP path owns this mapping."""
    with guard.db() as c:
        return bool(
            c.execute(
                "select 1 from links join subscriptions using(job) where peer=? and carrier=?",
                (peer, guard.norm(carrier)),
            ).fetchone()
        )


if __name__ == "__main__":
    run()
