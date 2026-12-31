"""Trusted local dispatch. No configurable external URL or network carrier."""

import os
import uuid

import requests

from .engine import first, lab, need


def allowed(mid, dst):
    """Invoked from the lab listener before a new simulator ticket is created."""
    import guard

    with guard.db() as db:
        row = db.execute(
            """select x.tenant,x.key from bindings x join requests r on r.k=x.key where r.job=?""",
            (mid,),
        ).fetchone()
    if not row:
        return False
    core = lab(row[0])
    with core.tx() as c:
        m = first(
            c,
            """select m.*,m.expires>clock_timestamp()+interval '1 second' as fresh from attempts a join messages m on a.job=m.id
        where a.attempt=%s and a.outcome in ('submitting','gateway_queued') and (gateway_id is null or gateway_id=%s)""",
            uuid.UUID(row[1]),
            mid,
        )
        return bool(
            m
            and m["snapshot"]["adapter"] == "jasmin_lab"
            and m["snapshot"]["wire"] == dst
            and core.permitted(c, m) is None
        )


def submit_lab(core, item):
    need(
        os.getenv("JAMPA_PHASE5") and os.getenv("JAMPA_PHASE5") == os.getenv("LABPG"),
        "no_gateway_lab",
    )
    import guard
    import send

    attempt = item["attempt"]
    with guard.db() as db:
        db.execute(
            "create table if not exists bindings(key text primary key, tenant text)"
        )
        db.execute(
            "insert into bindings values(?,?)", (attempt.hex, core.params["user"])
        )
    try:
        response = send.send(item["wire"], item["body"], dlr=True, key=attempt.hex)
    except requests.RequestException:
        core.finish(attempt, "unknown")
        return
    gateway_id = response["id"]
    if gateway_id:
        core.finish(attempt, "gateway_queued", gateway_id)
    else:
        core.finish(attempt, "unknown")


def sync_lab(core, attempt):
    """Read private Phase 4 evidence. Remain uncertain without proof."""
    import guard

    with core.tx() as c:
        a = first(c, "select * from attempts where attempt=%s", attempt)
        need(a, "unmatched")
    with guard.db() as db:
        if not db.execute(
            "select 1 from sqlite_master where name='bindings'"
        ).fetchone():
            return
        row = db.execute(
            """select r.job, a.status,l.carrier from requests r join bindings b on b.key=r.k
         join attempts a on a.id=r.job left join links l on l.job=r.job and l.peer='trial'
         where b.key=? and b.tenant=?""",
            (attempt.hex, core.params["user"]),
        ).fetchall()
    if len(row) != 1:
        return
    mid, status, ref = row[0]
    if not a["gateway_id"]:
        core.finish(attempt, "gateway_queued", mid)
    else:
        need(mid == a["gateway_id"], "wrong_gateway")
    if status in ("denied", "revoked", "stopped", "ESME_RINVDSTADR", "ESME_RTHROTTLED"):
        core.finish(attempt, "rejected")
    elif status == "ESME_ROK" and ref:
        core.finish(attempt, "accepted", ref)
        result = guard.resolve(mid)
        if result in ("DELIVRD", "UNDELIV"):
            core.receipt(
                a["account"],
                mid + ":terminal",
                ref,
                1,
                "delivered" if result == "DELIVRD" else "failed",
            )


def run_once(core):
    token = core.claim()
    if not token:
        return
    item = core.begin(token)
    if not item:
        return
    if item["adapter"] == "sim":
        core.finish(item["attempt"], "accepted", str(uuid.uuid4()))
    elif item["adapter"] == "jasmin_lab":
        submit_lab(core, item)
    return item["attempt"]


def round_robin(cores):
    return [run_once(core) for core in cores]


def cycle(cores):
    """Recover before claiming fresh work, with one turn per active tenant."""
    for core in cores:
        core.recover()
        with core.tx() as c:
            attempts = c.execute("""select a.attempt from attempts a join messages m on a.job=m.id
            where m.snapshot->>'adapter'='jasmin_lab' and m.state in ('submitting','gateway_queued','unknown','accepted')
            and a.outcome in ('submitting','gateway_queued','unknown','accepted') order by a.started""").fetchall()
        for row in attempts:
            sync_lab(core, row["attempt"])
    return round_robin(cores)


def serve(cores, stop, interval=0.5):
    while not stop.is_set():
        if not any(cycle(cores)):
            stop.wait(interval)
