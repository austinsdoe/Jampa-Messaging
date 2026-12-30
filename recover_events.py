"""Lab application inbox. Recovery uses proof from the durable receipt table only."""

import guard


def ingest(job, status, source):
    with guard.db() as c:
        c.execute(
            "create table if not exists inbox(job text primary key,status text,source text)"
        )
        if status not in ("DELIVRD", "UNDELIV", "EXPIRED", "REJECTD"):
            return False
        old = c.execute("select status from inbox where job=?", (job,)).fetchone()
        if old and old[0] != status:
            raise ValueError("conflicting terminal result: hold for review")
        return bool(
            c.execute(
                "insert or ignore into inbox values(?,?,?)", (job, status, source)
            ).rowcount
        )


def recover(job):
    return ingest(job, guard.resolve(job), "receipt journal")
