"""Probe a fully unavailable cache, repeated destinations and independent keys."""

import collections
import time

from suite import control, check, events, guard, send, wait

destinations = ["99940091", "99930092", "99900093", "99950094"]
guard.grant(destinations)
jobs = {}
for i in range(100):
    if i == 4:
        assert wait(lambda: sum(e["kind"] == "submit" for e in events()) == 4)
        control("pause")
        time.sleep(2.3)
        with guard.db() as c:
            check(
                "delayed receipt retained across disconnect",
                c.execute("select count(*) from peer_pending").fetchone()[0] >= 1,
            )
        control("resume")
        assert wait(lambda: control("") == "1")
    d = destinations[i % len(destinations)]
    response = send.send(d, dlr=True, key=f"outage-{i}")
    if response["id"]:
        jobs[response["id"]] = (d, "UNDELIV" if d.startswith("9993") else "DELIVRD")
check("100 distinct jobs while Redis unavailable", len(jobs) == 100, len(jobs))


def done():
    with guard.db() as c:
        return (
            c.execute("select count(*) from outbox where state='acked'").fetchone()[0]
            == 200
        )


wait(done, 60)
time.sleep(1)
seen = collections.defaultdict(list)
wire = collections.Counter()
for e in events():
    if e["kind"] == "callback":
        seen[e["id"]].append(e["message_status"])
    elif e["kind"] == "submit":
        wire[e["dst"]] += 1
check(
    "reused destinations keep separate receipt identities",
    len(seen) == 100
    and all(seen[j] == ["ESME_ROK", expected] for j, (_, expected) in jobs.items()),
    sum(map(len, seen.values())),
)
check(
    "100 submissions across four destinations",
    wire == collections.Counter({d: 25 for d in destinations}),
    sorted(wire.values()),
)
check("all 200 callbacks acknowledged during outage", done())
with guard.db() as c:
    check(
        "duplicate receipts collapse into 100 terminal records",
        c.execute("select count(*) from receipts").fetchone()[0] == 100,
    )
    check(
        "no ambiguous outbox entries",
        c.execute("select count(*) from outbox where state!='acked'").fetchone()[0]
        == 0,
    )
    check(
        "peer received all DLR acknowledgments",
        c.execute("select count(*) from peer_pending").fetchone()[0] == 0,
    )
