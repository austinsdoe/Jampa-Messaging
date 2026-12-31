"""Lab-only, single node submit fence. No commercial routes."""

import os
import sqlite3
import time
from contextlib import contextmanager


@contextmanager
def db():
    c = sqlite3.connect(os.environ["JAMPA_DB"], timeout=5)
    try:
        with c:
            yield c
    finally:
        c.close()


def init():
    with db() as c:
        c.executescript("""
        pragma journal_mode=WAL;
        create table if not exists tickets(n integer primary key autoincrement,job text,dst text, outcome text,carrier text,closed integer default 0);
        create table if not exists attempts(id text primary key, dst text, status text, ts real);
        create table if not exists blocks(dst text primary key, reason text);
        create table if not exists grants(dst text primary key, expires real);
        """)


def claim(mid, dst):
    if isinstance(dst, bytes):
        dst = dst.decode("ascii")
    if os.getenv("JAMPA_PHASE5"):
        from core.worker import allowed

        if not allowed(mid, dst):
            with db() as c:
                c.execute(
                    "insert or ignore into attempts values(?,?,?,?)",
                    (mid, dst, "denied", time.time()),
                )
            return False
    with db() as c:
        c.execute("begin immediate")
        reason = c.execute(
            "select reason from blocks where dst in (?, '*')", (dst,)
        ).fetchone()
        allowed = c.execute(
            "select 1 from grants where dst=? and expires>?", (dst, time.time())
        ).fetchone()
        state = (
            reason[0]
            if reason
            else "inflight"
            if allowed and dst.startswith("999") and dst.isdigit()
            else "denied"
        )
        c.execute(
            "delete from attempts where id=? and dst=? and status='retryable'",
            (mid, dst),
        )
        inserted = c.execute(
            "insert or ignore into attempts values(?,?,?,?)",
            (mid, dst, state, time.time()),
        ).rowcount
        if inserted and state == "inflight":
            c.execute("insert into tickets(job,dst) values(?,?)", (mid, dst))
        return bool(inserted and state == "inflight")


def mark(mid, status):
    with db() as c:
        c.execute(
            'update attempts set status=? where id=? and status="inflight"',
            (status, mid),
        )


def grant(dsts, ttl=3600):
    with db() as c:
        c.executemany(
            "insert or replace into grants values(?,?)",
            [(d, time.time() + ttl) for d in dsts],
        )


def block(dst, reason):
    with db() as c:
        if reason:
            c.execute("insert or replace into blocks values(?,?)", (dst, reason))
        else:
            c.execute("delete from blocks where dst=?", (dst,))


# Secondary evidence for the single-tenant durable test. No payloads.
def ledger():
    with db() as c:
        c.executescript("""
        create table if not exists links(peer text,carrier text,job text,primary key(peer,carrier,job));
        create table if not exists receipts(peer text,carrier text,status text,primary key(peer,carrier,status));
        """)


def norm(value):
    return value.decode("ascii") if isinstance(value, bytes) else str(value)


def link(peer, carrier, job):
    with db() as c:
        c.execute(
            "insert or ignore into links values(?,?,?)", (peer, norm(carrier), job)
        )


def receipt(peer, carrier, status):
    with db() as c:
        c.execute(
            "insert or ignore into receipts values(?,?,?)",
            (peer, norm(carrier), norm(status)),
        )


def resolve(job):
    with db() as c:
        rows = c.execute(
            """select distinct r.status from links l join receipts r using(peer,carrier)
        where l.job=? and (select count(*) from links x where x.peer=l.peer and x.carrier=l.carrier)=1""",
            (job,),
        ).fetchall()
        return rows[0][0] if len(rows) == 1 else "review"


if __name__ == "__main__":
    init()
    ledger()
    import recovery

    recovery.init()


def permitted(dst):
    dst = norm(dst)
    if not dst.startswith("999") or not dst.isdigit():
        return False
    with db() as c:
        return bool(
            c.execute(
                "select 1 from grants where dst=? and expires>? and not exists(select 1 from blocks where dst in (?, '*'))",
                (dst, time.time(), dst),
            ).fetchone()
        )


def _box():
    from cryptography.fernet import Fernet
    from pathlib import Path

    return Fernet((Path(os.environ["ROOT_PATH"]) / "queue.key").read_bytes())


def seal(mid, cid, content):
    return _box().encrypt(
        norm(mid).encode() + b"\0" + norm(cid).encode() + b"\0" + content
    )


def unseal(mid, cid, token):
    job, peer, payload = _box().decrypt(token).split(b"\0", 2)
    if job != norm(mid).encode() or peer != norm(cid).encode():
        raise ValueError("queue identity mismatch")
    return payload
