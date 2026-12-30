"""Additional loopback checks. Run with an isolated, configured gateway."""

import concurrent.futures
import json
import sys

from suite import D, check, events, guard, send, wait


def notifications(job):
    return [
        r["message_status"]
        for r in events()
        if r.get("kind") == "callback" and r.get("id") == job
    ]


if sys.argv[1] == "pause":
    d = "99904440"
    guard.grant([d])
    job = send.send(d, dlr=True)["id"]
    assert job and wait(lambda: guard.resolve(job) == "DELIVRD")
    check("no callback while worker is stopped", notifications(job) == [])
    (D / "pending.json").write_text(json.dumps(job))
elif sys.argv[1] == "resume":
    job = json.loads((D / "pending.json").read_text())
    check(
        "worker restart delivers in order",
        wait(lambda: notifications(job) == ["ESME_ROK", "DELIVRD"]),
    )
    d = "99904441"
    guard.grant([d])
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        sends = list(pool.map(lambda _: send.send(d, key="ref-401"), range(16)))
    keys = {x["id"] for x in sends}
    check("16 HTTP retries share one ID", len(keys) == 1 and None not in keys)
    check(
        "key payload mismatch rejected",
        send.send(d, "different", key="ref-401")["code"] == 409,
    )
    check(
        "only one keyed submission",
        wait(lambda: sum(e.get("dst") == d for e in events()) == 1),
    )
    (D / "request.json").write_text(json.dumps(sends[0]))
    dst = "99904447"
    guard.grant([dst])
    (D / "drop_ack").touch()
    job = send.send(dst, dlr=True)["id"]
    check(
        "lost callback ACK retried and consumed once",
        job
        and wait(
            lambda: (
                notifications(job) == ["ESME_ROK", "DELIVRD"]
                and any(
                    e.get("kind") == "duplicate_ack" and e.get("id") == job
                    for e in events()
                )
            )
        ),
    )
    for level in (1, 2):
        dst = "9990445" + str(level)
        guard.grant([dst])
        x = send.send(dst, dlr=True, **{"dlr-level": level, "dlr-method": "GET"})
        check(
            "GET callback level " + str(level),
            wait(
                lambda x=x, level=level: (
                    notifications(x["id"]) == [["ESME_ROK"], ["DELIVRD"]][level - 1]
                )
            ),
        )
elif sys.argv[1] == "restart":
    record = json.loads((D / "request.json").read_text())
    retry = send.send(record["dst"], key="ref-401")
    check(
        "key survives gateway restart",
        record["id"]
        and retry["id"] == record["id"]
        and sum(e.get("dst") == record["dst"] for e in events()) == 1,
    )
    with guard.db() as c:
        check(
            "no stranded attempts",
            not c.execute(
                "select count(*) from attempts where status in ('uncertain','inflight','retryable','review')"
            ).fetchone()[0],
        )
        check(
            "all queued callbacks acknowledged",
            not c.execute(
                "select count(*) from outbox where state!='acked'"
            ).fetchone()[0],
        )
